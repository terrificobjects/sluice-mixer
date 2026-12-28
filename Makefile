# System-wide install (used by the Arch package):
#   make && sudo make install           (PREFIX=/usr by default)
# Per-user install without root: ./install.sh
PREFIX  ?= /usr
DESTDIR ?=
LIBDIR  := $(PREFIX)/lib/sluice
BINDIR  := $(PREFIX)/bin
SHARE   := $(PREFIX)/share

all:
	$(MAKE) -C meter

install: all
	install -d $(DESTDIR)$(LIBDIR)/sluice $(DESTDIR)$(LIBDIR)/bin $(DESTDIR)$(LIBDIR)/meter \
	           $(DESTDIR)$(BINDIR) $(DESTDIR)$(SHARE)/applications \
	           $(DESTDIR)$(SHARE)/icons/hicolor/scalable/apps \
	           $(DESTDIR)$(PREFIX)/lib/systemd/user $(DESTDIR)$(SHARE)/doc/sluice-mixer
	install -m644 sluice/*.py $(DESTDIR)$(LIBDIR)/sluice/
	install -m755 bin/sluice bin/sluice-engine bin/sluice-setup bin/sluicectl $(DESTDIR)$(LIBDIR)/bin/
	cp -r --no-preserve=ownership,mode plasma $(DESTDIR)$(LIBDIR)/
	PYTHONPATH=. python3 -P -m sluice.widgets install $(DESTDIR)$(SHARE)/plasma/plasmoids
	install -m755 meter/sluice-meter $(DESTDIR)$(LIBDIR)/meter/
	for b in sluice sluice-engine sluice-setup sluicectl; do \
	    ln -sf ../lib/sluice/bin/$$b $(DESTDIR)$(BINDIR)/$$b; done
	sed 's|@BINDIR@|$(BINDIR)|g' data/io.sluice.Mixer.desktop.in \
	    > $(DESTDIR)$(SHARE)/applications/io.sluice.Mixer.desktop
	install -m644 data/icons/hicolor/scalable/apps/io.sluice.Mixer.svg \
	    $(DESTDIR)$(SHARE)/icons/hicolor/scalable/apps/
	sed 's|@BINDIR@|$(BINDIR)|g; s|file://@APPDIR@/README.md|file://$(SHARE)/doc/sluice-mixer/README.md|' \
	    data/sluice-engine.service.in > $(DESTDIR)$(PREFIX)/lib/systemd/user/sluice-engine.service
	install -m644 README.md docs/API.md $(DESTDIR)$(SHARE)/doc/sluice-mixer/
	install -Dm644 LICENSE $(DESTDIR)$(SHARE)/licenses/sluice-mixer/LICENSE

clean:
	$(MAKE) -C meter clean
	rm -rf sluice/__pycache__

.PHONY: all install clean
