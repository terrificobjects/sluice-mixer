/*
 * sluice-meter: a PipeWire filter node with one input port per name given on
 * the command line. It never links itself; the caller links ports with
 * pw-link. About 30 times a second it prints one line to stdout with the
 * peak level (linear, 0..1+) seen on each port since the previous line:
 *
 *     sluice-meter [--name NODE_NAME] port1 port2 ...
 *     -> "0.0123 0.4567 ...\n"
 *
 * It exits when stdin closes, so it never outlives the app that started it.
 */
#include <errno.h>
#include <math.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <unistd.h>

#include <pipewire/filter.h>
#include <pipewire/pipewire.h>

#define MAX_PORTS 128

struct port {
	int index;
};

struct data {
	struct pw_main_loop *loop;
	struct pw_filter *filter;
	struct spa_source *timer;
	struct spa_source *stdin_src;
	int n_ports;
	struct port *ports[MAX_PORTS];
	/* peaks as float bit patterns: for values >= 0 the bit order matches the
	 * numeric order, so plain integer atomics work */
	uint32_t peak[MAX_PORTS];
};

static void on_process(void *userdata, struct spa_io_position *position)
{
	struct data *d = userdata;
	uint32_t n_samples = position->clock.duration;

	for (int i = 0; i < d->n_ports; i++) {
		float *in = pw_filter_get_dsp_buffer(d->ports[i], n_samples);
		if (in == NULL)
			continue;
		float m = 0.0f;
		for (uint32_t s = 0; s < n_samples; s++) {
			float v = fabsf(in[s]);
			if (v > m)
				m = v;
		}
		uint32_t bits;
		memcpy(&bits, &m, sizeof(bits));
		if (bits > __atomic_load_n(&d->peak[i], __ATOMIC_RELAXED))
			__atomic_store_n(&d->peak[i], bits, __ATOMIC_RELAXED);
	}
}

static const struct pw_filter_events filter_events = {
	PW_VERSION_FILTER_EVENTS,
	.process = on_process,
};

static void on_timer(void *userdata, uint64_t expirations)
{
	struct data *d = userdata;
	char line[MAX_PORTS * 12 + 2];
	size_t len = 0;

	for (int i = 0; i < d->n_ports; i++) {
		uint32_t bits = __atomic_exchange_n(&d->peak[i], 0u, __ATOMIC_RELAXED);
		float v;
		memcpy(&v, &bits, sizeof(v));
		/* other programs choose these numbers: keep each one short (at
		 * most "999.00000" and a space) so that the line always fits */
		if (!isfinite(v))
			v = 0.0f;
		if (v > 999.0f)
			v = 999.0f;
		int n = snprintf(line + len, sizeof(line) - len, i ? " %.5f" : "%.5f", v);
		if (n < 0 || (size_t)n >= sizeof(line) - len - 1)
			break;
		len += (size_t)n;
	}
	line[len++] = '\n';
	if (write(STDOUT_FILENO, line, len) < 0 && errno == EPIPE)
		pw_main_loop_quit(d->loop);
}

static void on_stdin(void *userdata, int fd, uint32_t mask)
{
	struct data *d = userdata;
	char buf[256];

	if (mask & (SPA_IO_HUP | SPA_IO_ERR)) {
		pw_main_loop_quit(d->loop);
		return;
	}
	ssize_t r = read(fd, buf, sizeof(buf));
	if (r <= 0)
		pw_main_loop_quit(d->loop);
}

static void do_quit(void *userdata, int signal_number)
{
	struct data *d = userdata;
	pw_main_loop_quit(d->loop);
}

int main(int argc, char *argv[])
{
	struct data d = { 0 };
	const char *node_name = "sluice.meters";
	int first = 1;

	prctl(PR_SET_PDEATHSIG, SIGTERM);
	prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0);
	signal(SIGPIPE, SIG_IGN);

	if (argc > 2 && strcmp(argv[1], "--name") == 0) {
		node_name = argv[2];
		first = 3;
	}
	if (argc - first < 1 || argc - first > MAX_PORTS) {
		fprintf(stderr, "usage: %s [--name NODE] port...\n", argv[0]);
		return 2;
	}

	pw_init(&argc, &argv);
	d.loop = pw_main_loop_new(NULL);
	if (d.loop == NULL) {
		fprintf(stderr, "cannot create the main loop\n");
		return 1;
	}
	struct pw_loop *l = pw_main_loop_get_loop(d.loop);
	pw_loop_add_signal(l, SIGINT, do_quit, &d);
	pw_loop_add_signal(l, SIGTERM, do_quit, &d);

	d.filter = pw_filter_new_simple(
		l, node_name,
		pw_properties_new(
			PW_KEY_NODE_NAME, node_name,
			PW_KEY_NODE_DESCRIPTION, "Sluice level meters",
			PW_KEY_MEDIA_TYPE, "Audio",
			PW_KEY_MEDIA_CATEGORY, "Capture",
			PW_KEY_MEDIA_ROLE, "DSP",
			PW_KEY_MEDIA_NAME, "Sluice level meters",
			PW_KEY_NODE_AUTOCONNECT, "false",
			"node.dont-reconnect", "true",
			"node.always-process", "true",
			NULL),
		&filter_events, &d);
	if (d.filter == NULL) {
		fprintf(stderr, "cannot create the filter\n");
		return 1;
	}

	for (int i = first; i < argc; i++) {
		struct port *p = pw_filter_add_port(
			d.filter, PW_DIRECTION_INPUT, PW_FILTER_PORT_FLAG_MAP_BUFFERS,
			sizeof(struct port),
			pw_properties_new(PW_KEY_FORMAT_DSP, "32 bit float mono audio",
					  PW_KEY_PORT_NAME, argv[i], NULL),
			NULL, 0);
		if (p == NULL) {
			fprintf(stderr, "cannot add port %s\n", argv[i]);
			return 1;
		}
		p->index = d.n_ports;
		d.ports[d.n_ports++] = p;
	}

	if (pw_filter_connect(d.filter, PW_FILTER_FLAG_RT_PROCESS, NULL, 0) < 0) {
		fprintf(stderr, "cannot connect filter\n");
		return 1;
	}

	d.timer = pw_loop_add_timer(l, on_timer, &d);
	struct timespec iv = { 0, 33 * 1000 * 1000 };
	pw_loop_update_timer(l, d.timer, &iv, &iv, false);
	d.stdin_src = pw_loop_add_io(l, STDIN_FILENO, SPA_IO_IN | SPA_IO_HUP | SPA_IO_ERR,
				     false, on_stdin, &d);

	pw_main_loop_run(d.loop);

	pw_filter_destroy(d.filter);
	pw_main_loop_destroy(d.loop);
	pw_deinit();
	return 0;
}
