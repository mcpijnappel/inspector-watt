#!/bin/sh
# Inspector Watt: gives this PC's user access to the instruments on USB, with one udev rule file. And, on its own
# command, lets the app restart and shut down this PC.
#
# Please read it before you run it as root. It downloads and installs nothing, and says what it will do before it does
# anything. The rules: one file (/etc/udev/rules.d/70-inspector-watt.rules), which udev reads. Restart and shut down:
# a small helper, two systemd units and a tmpfiles.d line (the app leaves a request, the helper runs poweroff or reboot).
#
#   sudo sh setup.sh                  install the rules (asks first)
#   sudo sh setup.sh add 0403:6015    the same, with one more adapter (its USB ids, vendor:product)
#   sudo sh setup.sh remove           undo it
#   sudo sh setup.sh power            let the app restart and shut down this PC (asks first)
#   sudo sh setup.sh power remove     undo that
#   sh setup.sh check                 what is plugged in, may you open it, can the app restart this PC? (changes nothing)
#   sh setup.sh print                 show the rules (changes nothing)
#   sh setup.sh print power           show the restart / shut down helper and its units (changes nothing)
#
#   --dry-run          say what it would do, and do nothing
#   --yes              don't ask
#   --desktop          access for whoever is logged in at this PC's desktop
#   --headless[=USER]  access for one user, always (a PC nobody is logged in at); default: who ran sudo
#   Neither: what was chosen before, else desktop when this PC starts one.
#
# Linux with systemd's udev. The rules only give access, and the names /dev/ppk2, /dev/dut-usb and /dev/dut-uart;
# which adapter is the board's is picked in the app (Settings > Instruments).
set -eu
umask 022

DIR=/etc/udev/rules.d
RULES=$DIR/70-inspector-watt.rules
OLD=$RULES.old                 # a file of yours that was there before; udev only reads *.rules
MARK='# Written by Inspector Watt setup.sh.'
VERSION=1

# The known devices: ids, kind, name. Keep in step with KNOWN in capture/src/capture/ports.py (CI compares them).
known() {
  cat <<'EOF'
1915:c00a ppk2 Nordic PPK2
303a:1001 board ESP32 USB-Serial/JTAG
2e8a:* board RP2040 / RP2350 board
1a86:7523 uart CH340
1a86:5523 uart CH341
1a86:55d3 uart CH343
1a86:55d4 uart CH9102
10c4:ea60 uart CP210x
10c4:ea70 uart CP2105
0403:6001 uart FT232R
0403:6010 uart FT2232
0403:6011 uart FT4232
0403:6014 uart FT232H
0403:6015 uart FT-X
0925:3881 analyzer FX2 logic analyzer
1d50:608c analyzer FX2 logic analyzer (fx2lafw)
04b4:8613 analyzer FX2 logic analyzer (blank)
EOF
}

# The rules. @ACCESS@ becomes TAG+="uaccess" (the desktop user) or OWNER="name" (headless).
# The file must sort before 73-seat-late.rules (uaccess is applied there) and after 60-serial.rules (ID_* is set there).
rules() {
  cat <<'EOF'

# Nordic Power Profiler Kit II: interface 01 = the data port, 03 = a second port (unused)
SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="1915", ENV{ID_MODEL_ID}=="c00a", ENV{ID_USB_INTERFACE_NUM}=="01", SYMLINK+="ppk2", @ACCESS@
SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="1915", ENV{ID_MODEL_ID}=="c00a", ENV{ID_USB_INTERFACE_NUM}=="03", SYMLINK+="ppk2-aux", @ACCESS@

# The board's own USB, ESP32 (USB-Serial/JTAG). ModemManager must leave it alone: its probing opens the port, and the
# firmware counts an open port as "USB connected" (no deep sleep). Suspended right away while the port is closed: with
# no USB traffic the firmware sees "not plugged in" (Arduino counts a merely enumerated port as connected at boot, which
# keeps the board awake about 0.6 s longer per wake).
SUBSYSTEM=="usb", ATTR{idVendor}=="303a", ATTR{idProduct}=="1001", ENV{ID_MM_DEVICE_IGNORE}="1", ATTR{power/autosuspend_delay_ms}="0", ATTR{power/control}="auto"
SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="303a", ENV{ID_MODEL_ID}=="1001", SYMLINK+="dut-usb", @ACCESS@, ENV{ID_MM_DEVICE_IGNORE}="1"

# The board's own USB, RP2040 / RP2350: its serial port, and the boot loader (2e8a:0003, 2e8a:000f) for flashing
SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="2e8a", SYMLINK+="dut-usb", @ACCESS@, ENV{ID_MM_DEVICE_IGNORE}="1"
SUBSYSTEM=="usb", ATTR{idVendor}=="2e8a", @ACCESS@, ENV{ID_MM_DEVICE_IGNORE}="1"

# Logic analyzers with an FX2 chip (nanoDLA, "Saleae" clones): before and after sigrok loads its firmware
SUBSYSTEM=="usb", ATTR{idVendor}=="0925", ATTR{idProduct}=="3881", @ACCESS@, ENV{ID_MM_DEVICE_IGNORE}="1"
SUBSYSTEM=="usb", ATTR{idVendor}=="1d50", ATTR{idProduct}=="608c", @ACCESS@, ENV{ID_MM_DEVICE_IGNORE}="1"
SUBSYSTEM=="usb", ATTR{idVendor}=="04b4", ATTR{idProduct}=="8613", @ACCESS@, ENV{ID_MM_DEVICE_IGNORE}="1"

# USB-UART adapters: access only (the CH343 has a name too, from before the app had a port choice)
SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="1a86", ENV{ID_MODEL_ID}=="55d3", SYMLINK+="dut-uart", @ACCESS@
EOF
  known | while read -r id kind _; do
    if [ "$kind" = uart ] && [ "$id" != 1a86:55d3 ]; then uart_rule "$id"; fi
  done
}

uart_rule() {
  printf 'SUBSYSTEM=="tty", ENV{ID_VENDOR_ID}=="%s", ENV{ID_MODEL_ID}=="%s", @ACCESS@\n' "${1%:*}" "${1#*:}"
}

say() { printf '%s\n' "$*"; }
die() { printf 'setup.sh: %s\n' "$*" >&2; exit 1; }
ours() { [ -f "$RULES" ] && grep -qF "$MARK" "$RULES"; }

is_known() {
  known | while read -r id _; do
    # shellcheck disable=SC2254  # a pattern (2e8a:*)
    case "$1" in $id) echo yes ;; esac
  done | grep -q yes
}

added_before() { if ours; then sed -n 's/^# added \([0-9a-f]\{4\}:[0-9a-f]\{4\}\)$/\1/p' "$RULES"; fi; }

# Who gets access: "desktop", or a user's name. From the option, else the file that's there, else what this PC is.
pick_access() {
  if [ "$ACCESS" = desktop ]; then return; fi
  if [ "$ACCESS" = headless ]; then
    ACCESS=${SUDO_USER:-}
    if [ -z "$ACCESS" ] && [ "$(id -u)" != 0 ]; then ACCESS=$(id -un); fi
    [ -n "$ACCESS" ] || die "which user gets access? Give it: --headless=NAME"
  elif [ -z "$ACCESS" ]; then
    if ours; then ACCESS=$(sed -n 's/^# access: //p' "$RULES" | head -n 1); fi
    if [ -z "$ACCESS" ]; then
      if [ "$(systemctl get-default 2>/dev/null || true)" = graphical.target ]; then ACCESS=desktop
      else ACCESS=headless; pick_access; return; fi
    fi
    if [ "$ACCESS" = desktop ]; then return; fi
  fi
  # It ends up in a rule: a plain user name that exists, nothing else.
  case "$ACCESS" in
    *[!A-Za-z0-9_.-]* | -* | '') die "not a user name: $ACCESS" ;;
  esac
  id -u "$ACCESS" >/dev/null 2>&1 || die "there is no user '$ACCESS' on this PC"
}

# The whole file, for $ACCESS and the adapters in $ADDED.
content() {
  say "$MARK"
  say "# Don't edit it: run setup.sh again (undo: sudo sh setup.sh remove)."
  say "# version: $VERSION"
  say "# access: $ACCESS"
  if [ "$ACCESS" = desktop ]; then by='TAG+="uaccess"'; else by="OWNER=\"$ACCESS\""; fi
  {
    rules
    for id in $ADDED; do
      say ''
      say "# added $id"
      uart_rule "$id"
    done
  } | sed "s/@ACCESS@/$by/"
}

who() { if [ "$ACCESS" = desktop ]; then say "whoever is logged in at the desktop"; else say "the user $ACCESS"; fi; }

# confirm TOOL: after --dry-run, without root, or without the tool it needs (udevadm, systemctl), it stops here.
confirm() {
  if [ "$DRY" = 1 ]; then
    say ''
    say "Nothing was changed (--dry-run)."
    exit 0
  fi
  [ "$(id -u)" = 0 ] || die "this needs root: sudo sh setup.sh${CMDLINE:+ $CMDLINE}"
  if [ "$1" = udevadm ]; then
    command -v udevadm >/dev/null 2>&1 || die "udevadm not found: this PC doesn't use systemd's udev"
  elif ! command -v systemctl >/dev/null 2>&1 || ! command -v systemd-tmpfiles >/dev/null 2>&1; then
    die "systemctl not found: this PC doesn't use systemd"
  fi
  if [ "$YES" != 1 ]; then
    [ -t 0 ] || die "it asks before it changes anything: run it from a file in a terminal (or with --yes)"
    printf '\nGo ahead? [y/N] '
    read -r answer || answer=
    case "$answer" in y | Y | yes | YES) ;; *) say "Nothing was changed."; exit 1 ;; esac
  fi
}

apply() {
  udevadm control --reload
  udevadm trigger --subsystem-match=usb --subsystem-match=tty
  udevadm settle --timeout=10 || true
}

install_rules() {
  ADDED=$(added_before)
  if [ -n "$1" ]; then
    id=$(printf '%s' "$1" | tr 'A-F' 'a-f')
    case "$id" in
      [0-9a-f][0-9a-f][0-9a-f][0-9a-f]:[0-9a-f][0-9a-f][0-9a-f][0-9a-f]) ;;
      *) die "give the adapter's USB ids as vendor:product, e.g. 0403:6015 (lsusb shows them)" ;;
    esac
    if is_known "$id"; then say "$id is in the rules already."
    elif ! printf '%s\n' "$ADDED" | grep -qx "$id"; then ADDED="$ADDED $id"; fi
  fi
  pick_access
  new=$(content)
  say "Inspector Watt: USB access for this PC"
  say ''
  if [ -f "$RULES" ] && [ ! -L "$RULES" ] && [ "$(cat "$RULES")" = "$new" ]; then
    say "The rules are installed already, nothing to do. Access for: $(who)."
    say "An adapter that was plugged in before: unplug it and plug it in again."
    exit 0
  fi
  say "This will:"
  say "  1. write $RULES"
  say "     (PPK2, ESP32 and RP2 boards, FX2 logic analyzers, CH340 / CH343 / CP210x / FTDI adapters)"
  for id in $ADDED; do say "     and your adapter $id"; done
  keep=0
  if [ -e "$RULES" ] || [ -L "$RULES" ]; then
    if ours && [ ! -L "$RULES" ]; then say "     (replaces the one setup.sh wrote before)"
    else
      [ ! -e "$OLD" ] && [ ! -L "$OLD" ] || die "$RULES isn't setup.sh's, and $OLD is there already: move one of them away first"
      keep=1
      say "     (the file that's there now is kept as $OLD)"
    fi
  fi
  say "  2. reload the udev rules and apply them"
  say "Access for: $(who)."
  if [ "$ACCESS" = desktop ]; then say "(no desktop on this PC? --headless gives it to one user)"; fi
  say "Nothing is downloaded or installed."
  say "Undo: sudo sh setup.sh remove"
  confirm udevadm
  mkdir -p "$DIR"
  tmp=$(mktemp "$RULES.XXXXXX")
  trap 'rm -f "$tmp"' EXIT
  printf '%s\n' "$new" >"$tmp"
  chmod 644 "$tmp"
  if [ "$keep" = 1 ]; then mv "$RULES" "$OLD"; fi
  mv -f "$tmp" "$RULES"
  trap - EXIT
  apply
  say ''
  say "Done. Unplug the instruments and plug them in again."
  if [ -n "${SUDO_UID:-}" ] && { [ "$SUDO_UID" != 1000 ] || [ "${SUDO_GID:-1000}" != 1000 ]; }; then
    say "Your user id isn't 1000: put UID=$SUDO_UID and GID=${SUDO_GID:-1000} in .env (next to compose.yaml)."
  fi
}

remove_rules() {
  if [ ! -e "$RULES" ] && [ ! -L "$RULES" ]; then say "No rules installed, nothing to do."; exit 0; fi
  if [ -L "$RULES" ] || ! ours; then die "$RULES wasn't written by setup.sh: leaving it alone"; fi
  say "This will:"
  say "  1. delete $RULES"
  if [ -e "$OLD" ]; then say "     and put back the one that was there before ($OLD)"; fi
  say "  2. reload the udev rules and apply them"
  confirm udevadm
  rm -f "$RULES"
  if [ -e "$OLD" ] || [ -L "$OLD" ]; then mv "$OLD" "$RULES"; fi
  apply
  say "Done. Access goes when the instruments are unplugged."
}

# One line per USB device that is known, added, or has a serial port. IW_SYS and IW_DEV: the tests' made-up /sys and /dev.
check() {
  sys=${IW_SYS:-/sys} dev=${IW_DEV:-/dev}
  row() { printf '%-10s %s\n' "$1" "$2"; }
  if ! ours; then row Rules "not installed (sudo sh setup.sh)"
  elif grep -qx "# version: $VERSION" "$RULES"; then row Rules "installed, this version ($(sed -n 's/^# access: /access: /p' "$RULES"))"
  else row Rules "installed, another version: run sudo sh setup.sh again"; fi
  if ! power_installed; then row Power "the app can't restart or shut down this PC (sudo sh setup.sh power)"
  elif power_same; then row Power "the app can restart and shut down this PC"
  else row Power "set up, another version: run sudo sh setup.sh power again"; fi
  if ! command -v docker >/dev/null 2>&1; then row Docker "not found"
  elif ! docker info >/dev/null 2>&1; then row Docker "not running, or you may not use it (sudo usermod -aG docker \$USER, then log in again)"
  elif ! docker compose version >/dev/null 2>&1; then row Docker "running, but without the compose plugin"
  else row Docker "running, you may use it"; fi
  if [ "$(id -u)" = 0 ]; then row "User id" "root: run this without sudo, as the user who starts the containers"
  elif [ "$(id -u):$(id -g)" = 1000:1000 ]; then row "User id" "1000:1000 (the default, nothing to set)"
  else row "User id" "$(id -u):$(id -g): put UID=$(id -u) and GID=$(id -g) in .env"; fi
  say Devices
  found=0
  for d in "$sys"/bus/usb/devices/*; do
    [ -r "$d/idVendor" ] || continue
    id="$(cat "$d/idVendor"):$(cat "$d/idProduct")"
    ports=
    for t in "$d":*/tty/tty* "$d":*/ttyUSB*; do if [ -e "$t" ]; then ports="$ports ${t##*/}"; fi; done
    kind='' name=''
    while read -r k_id k_kind k_name; do
      # shellcheck disable=SC2254
      case "$id" in $k_id) kind=$k_kind name=$k_name ;; esac
    done <<EOF
$(known)
EOF
    if [ -z "$kind" ]; then
      [ -n "$ports" ] || continue
      name="$(cat "$d/product" 2>/dev/null || true)"
      if added_before | grep -qx "$id"; then kind=uart name="${name:-adapter} (added)"; fi
    fi
    found=1
    nodes=
    if [ "$kind" = analyzer ] || { [ "$kind" = board ] && [ -z "$ports" ]; }; then
      nodes=$(printf 'bus/usb/%03d/%03d' "$(cat "$d/busnum")" "$(cat "$d/devnum")")
    fi
    nodes="$nodes $ports"
    [ -n "$(printf '%s' "$nodes" | tr -d ' ')" ] || nodes='-'
    for n in $nodes; do
      if [ "$n" = - ]; then a="no port (is its driver loaded?)"
      elif [ -r "$dev/$n" ] && [ -w "$dev/$n" ]; then a=access
      elif [ -z "$kind" ]; then a="NO access, unknown adapter: sudo sh setup.sh add $id"
      elif ours; then a="NO access: unplug it and plug it in again"
      else a="NO access: run sudo sh setup.sh"; fi
      printf '  %-10s %-32s %-17s %s\n' "$id" "${name:-USB serial port}" "$n" "$a"
    done
  done
  [ "$found" = 1 ] || say "  none found"
  if command -v brltty >/dev/null 2>&1; then
    say "Other      brltty is installed and may take CH340 and CP210x adapters: remove it if one doesn't show up"
  fi
  for f in "$DIR/70-inspector-watt-analyzer.rules" "$DIR/70-power-tracker.rules"; do
    if [ -e "$f" ]; then say "Other      $f is from before setup.sh; it does no harm"; fi
  done
}

# Restart and shut down from the app ----------------------------------------------------------------------------------
# The app (the api container, as the UID in .env) leaves "poweroff <unix time>" or "reboot <unix time>" in $RUN/request
# (compose mounts $RUN into the api container). A systemd path unit sees it and starts a oneshot service, which runs the
# helper as root: it takes the request away, checks it, and runs systemctl poweroff or reboot. The containers get no
# extra rights. A tmpfiles.d line makes $RUN at every boot (the app's user may write in it), with $RUN/ready in it, which
# tells the app the helper is there.
RUN=/run/inspector-watt
HELPER=/usr/local/libexec/inspector-watt-power
PATH_UNIT=inspector-watt-power.path
SERVICE=inspector-watt-power.service
UNITS=/etc/systemd/system
TMPFILES=/etc/tmpfiles.d/inspector-watt.conf
POWER_VERSION=1

power_helper() {
  cat <<'HELPER_EOF'
#!/bin/sh
# Written by Inspector Watt setup.sh.
# Run (as root) by inspector-watt-power.service when the app leaves a request in the folder: "poweroff <unix time>" or
# "reboot <unix time>". It takes the request away before anything else, so it's never carried out twice, and ignores
# one that's older than a minute (or from the future). Nothing else is ever run. Undo: sudo sh setup.sh power remove
set -eu
dir=${1:-/run/inspector-watt}
req=$dir/request
took=$dir/.took
[ -e "$req" ] || [ -L "$req" ] || exit 0
mv -f "$req" "$took" 2>/dev/null || exit 0  # gone: the app took it back
line=
if [ -f "$took" ] && [ ! -L "$took" ]; then line=$(head -c 40 "$took" | head -n 1) || line=; fi
rm -f "$took" 2>/dev/null || true
case "$line" in "poweroff "* | "reboot "*) ;; *) echo "Ignored a request that isn't poweroff or reboot."; exit 0 ;; esac
word=${line%% *} at=${line#* }
case "$at" in '' | 0* | *[!0-9]* | ?????????????*) echo "Ignored a request without its time."; exit 0 ;; esac
age=$(($(date +%s) - at))
if [ "$age" -gt 60 ] || [ "$age" -lt -5 ]; then echo "Ignored a $word request from $age s ago."; exit 0; fi
echo "Inspector Watt asked to $word this computer."
exec systemctl --no-block "$word"
HELPER_EOF
}

path_unit() {
  cat <<EOF
$MARK Undo: sudo sh setup.sh power remove
[Unit]
Description=Inspector Watt: restart or shut down this computer when the app asks

[Path]
PathExists=$RUN/request
Unit=$SERVICE

[Install]
WantedBy=paths.target
EOF
}

service_unit() {
  cat <<EOF
$MARK Undo: sudo sh setup.sh power remove
[Unit]
Description=Inspector Watt: restart or shut down this computer when the app asks

[Service]
Type=oneshot
ExecStart=$HELPER $RUN
TimeoutStartSec=15
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
EOF
}

tmpfiles_conf() {
  cat <<EOF
$MARK Undo: sudo sh setup.sh power remove
# The folder the app leaves its requests in (user id ${OWNER% *} may write in it: the app's containers run as that
# user), and the sign for the app that the helper is there.
d $RUN 0755 $OWNER -
f+ $RUN/ready 0644 root root - power-helper $POWER_VERSION
EOF
}

power_targets() { printf '%s\n' "$HELPER" "$UNITS/$PATH_UNIT" "$UNITS/$SERVICE" "$TMPFILES"; }

power_content() {
  case "$1" in
    "$HELPER") power_helper ;;
    "$UNITS/$PATH_UNIT") path_unit ;;
    "$UNITS/$SERVICE") service_unit ;;
    "$TMPFILES") tmpfiles_conf ;;
  esac
}

power_ours() { [ -f "$1" ] && [ ! -L "$1" ] && grep -qF "$MARK" "$1"; }
power_installed() { for f in $(power_targets); do power_ours "$f" || return 1; done; }
power_same() {
  for f in $(power_targets); do
    # the tmpfiles line has a user id in it: any is fine here
    if [ "$f" = "$TMPFILES" ]; then grep -q "power-helper $POWER_VERSION\$" "$f" || return 1
    elif [ "$(cat "$f")" != "$(power_content "$f")" ]; then return 1; fi
  done
}

# Who may leave requests: the user who ran sudo (the app's containers run as UID / GID in .env, 1000 by default).
pick_owner() {
  OWNER="${SUDO_UID:-1000} ${SUDO_GID:-${SUDO_UID:-1000}}"
  case "$OWNER" in *[!0-9\ ]*) die "not a user id: $OWNER" ;; esac
}

install_power() {
  pick_owner
  say "Inspector Watt: restart and shut down this PC from the app"
  say ''
  same=1
  for f in $(power_targets); do
    if [ -e "$f" ] || [ -L "$f" ]; then
      power_ours "$f" || die "$f is there and wasn't written by setup.sh: leaving it alone (move it away first)"
    fi
    if [ ! -f "$f" ] || [ "$(cat "$f")" != "$(power_content "$f")" ]; then same=0; fi
  done
  if [ "$same" = 1 ] && systemctl is-enabled --quiet "$PATH_UNIT" 2>/dev/null; then
    say "It's set up already, nothing to do. Undo: sudo sh setup.sh power remove"
    exit 0
  fi
  say "This will:"
  say "  1. write $HELPER: takes a request the app left, checks it and runs"
  say "     systemctl poweroff or reboot (nothing else). Read it: sh setup.sh print power"
  say "  2. write $UNITS/$PATH_UNIT and $SERVICE:"
  say "     systemd runs the helper when the app leaves a request in $RUN"
  say "  3. write $TMPFILES: makes $RUN at every boot;"
  say "     user id ${OWNER% *} may write in it (the app's containers run as that user: UID in .env)"
  say "  4. turn it on: systemctl daemon-reload, enable --now $PATH_UNIT"
  say "Before it asks, the app stops a running recording and switches the board's power off."
  say "Anyone who can open the app can then restart or shut down this PC."
  say "Nothing is downloaded or installed."
  say "Undo: sudo sh setup.sh power remove"
  confirm systemctl
  for f in $(power_targets); do
    mkdir -p "${f%/*}"
    tmp=$(mktemp "$f.XXXXXX")
    trap 'rm -f "$tmp"' EXIT
    power_content "$f" >"$tmp"
    if [ "$f" = "$HELPER" ]; then chmod 755 "$tmp"; else chmod 644 "$tmp"; fi
    mv -f "$tmp" "$f"
    trap - EXIT
  done
  systemd-tmpfiles --create "$TMPFILES"
  systemctl daemon-reload
  systemctl enable --now "$PATH_UNIT"
  say ''
  say "Done. Restart and Shut down work in the app now (Settings > Health > This computer, and the ... menu)."
}

remove_power() {
  any=0
  for f in $(power_targets); do
    if [ -e "$f" ] || [ -L "$f" ]; then
      any=1
      power_ours "$f" || die "$f wasn't written by setup.sh: leaving it alone"
    fi
  done
  if [ "$any" = 0 ]; then say "The restart / shut down helper isn't set up, nothing to do."; exit 0; fi
  say "This will:"
  say "  1. turn it off: systemctl disable --now $PATH_UNIT"
  say "  2. delete $HELPER, the two units and $TMPFILES"
  say "  3. delete $RUN/ready, so the app shows the setup command again"
  confirm systemctl
  systemctl disable --now "$PATH_UNIT" >/dev/null 2>&1 || true
  for f in $(power_targets); do rm -f "$f"; done
  rm -f "$RUN/ready" "$RUN/request"
  systemctl daemon-reload
  say "Done. The app can't restart or shut down this PC any more."
}

print_power() {
  pick_owner
  for f in $(power_targets); do
    say "==> $f"
    power_content "$f"
    say ''
  done
}

usage() { sed -n '2,/^# which adapter/p' "$0" | sed 's/^# \{0,1\}//'; }

main() {
  DRY=0 YES=0 ACCESS='' CMD='' ARG='' CMDLINE=$*
  for a in "$@"; do
    case "$a" in
      --dry-run | -n) DRY=1 ;;
      --yes | -y) YES=1 ;;
      --desktop) ACCESS=desktop ;;
      --headless) ACCESS=headless ;;
      --headless=?*) ACCESS=${a#--headless=} ;;
      --help | -h) usage; exit 0 ;;
      -*) die "unknown option $a (--help)" ;;
      *)
        if [ -z "$CMD" ]; then CMD=$a
        elif [ -z "$ARG" ]; then ARG=$a
        else die "too many words: $a (--help)"; fi
        ;;
    esac
  done
  case "$CMD:$ARG" in
    *: | add:* | power:remove | print:power) ;;
    *) die "too many words: $ARG (--help)" ;;
  esac
  case "${CMD:-install}" in
    install) install_rules '' ;;
    add) [ -n "$ARG" ] || die "which adapter? e.g. setup.sh add 0403:6015"; install_rules "$ARG" ;;
    remove) remove_rules ;;
    power) if [ "$ARG" = remove ]; then remove_power; else install_power; fi ;;
    check) check ;;
    print) if [ "$ARG" = power ]; then print_power; else ADDED=$(added_before); pick_access; content; fi ;;
    help) usage ;;
    *) die "unknown command $CMD (--help)" ;;
  esac
}

main "$@"
