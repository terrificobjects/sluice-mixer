#!/bin/bash
# Build sluice-installer.run (one file: bootstrap.sh + the app).
#   installer/build.sh [OUTPUT FOLDER]
# Runs on any 64-bit PC, whatever this computer's own build settings are.
set -euo pipefail
src="$(cd "$(dirname "$0")/.." && pwd)"
out="$(mkdir -p "${1:-$src/dist}" && cd "${1:-$src/dist}" && pwd)"
work="$(mktemp -d)"
trap 'rm -rf -- "${work:?}"' EXIT
root="$work/root"
mkdir -p "$work/crt" "$root"/{sluice,bin,meter,data,plasma,installer}

cp "$src"/sluice/*.py "$root/sluice/"
cp "$src"/bin/* "$root/bin/"
cp -r "$src/data/." "$root/data/"
cp -r "$src/plasma/." "$root/plasma/"
cp "$src/README.md" "$src/LICENSE" "$root/"
cp "$src"/installer/{backend,wizard}.py "$root/installer/"
echo "Sluice app folder" > "$root/.sluice-app"

# CachyOS marks its C start-up files as needing a newer CPU; drop the mark
for o in crt1.o Scrt1.o crti.o crtn.o crtbegin.o crtbeginS.o crtend.o crtendS.o; do
    objcopy --remove-section .note.gnu.property "$(gcc -print-file-name=$o)" "$work/crt/$o"
done
cp "$src/meter/sluice-meter.c" "$work/"
(cd "$work" && gcc -B"$work/crt/" -march=x86-64 -mtune=generic -O2 -Wall -Wextra \
    -Wno-unused-parameter -U_FORTIFY_SOURCE -D_FORTIFY_SOURCE=3 -fstack-protector-strong \
    -fstack-clash-protection -fcf-protection -fPIE -pie -Wl,-z,relro,-z,now,-z,noexecstack \
    -s -o "$root/meter/sluice-meter" sluice-meter.c \
    $(pkg-config --cflags --libs libpipewire-0.3) -lm)
if readelf -n "$root/meter/sluice-meter" | grep -q 'ISA needed.*v[234]' ||
   objdump -d "$root/meter/sluice-meter" | grep -qE '%(ymm|zmm)'; then
    echo "sluice-meter would only run on newer CPUs" >&2; exit 1
fi

chmod -R u=rwX,go=rX "$root"
line=$(($(wc -l < "$src/installer/bootstrap.sh") + 1))
sed "s/@LINE@/$line/" "$src/installer/bootstrap.sh" > "$out/sluice-installer.run"
tar -C "$root" --owner=0 --group=0 --numeric-owner --sort=name \
    --mtime="@$(git -C "$src" log -1 --format=%ct)" -cJf - . >> "$out/sluice-installer.run"
chmod +x "$out/sluice-installer.run"
ls -l "$out/sluice-installer.run"
