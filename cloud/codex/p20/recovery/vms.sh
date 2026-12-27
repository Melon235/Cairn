#!/bin/sh
set -eu
export PATH=/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin HOME=/root LANG=C
/bin/busybox --install -s /bin
mount -t devtmpfs devtmpfs /dev
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t tmpfs tmpfs /run
mkdir -p /dev/shm
mount -t tmpfs tmpfs /dev/shm
stty -F /dev/ttyS0 -echo -ixon -opost
exec </dev/ttyS0 >/dev/ttyS0 2>&1
insmod /virtio.ko
for n in 1 2 3 4 5; do [ -b /dev/vda ] && break; sleep 1; done
test -b /dev/vda
test "$(ls /sys/class/net)" = lo
boot=$(cat /proc/sys/kernel/random/boot_id)
echo "P20 READY $(uname -r) $boot"

role=$(sed -n 's/.* p20=\([a-z]*\).*/\1/p' /proc/cmdline)
case "$role" in owner|standby|witness) ;; *) exit 2;; esac
set -o pipefail
zero=0.0000000000000000000000000000000000000000000000000000000000000000
read_tip() {
    head=$(dd if=/dev/vda bs=512 skip="$slot" count=1 2>/dev/null | tr -d '\000 \n')
    [ -n "$head" ] || head=$zero
}
persist() {
    [ "${#new}" -lt 100 ]
    printf '%-511s\n' "$new" >/run/update
    dd if=/run/update of=/dev/vda bs=512 seek="$slot" count=1 conv=notrunc,fsync 2>/dev/null
    read_tip
    [ "$head" = "$new" ]
}
while read -r verb slot nonce arg new; do
    [ "$verb" != END ] || break
    case "$slot" in ''|*[!0-9]*) exit 2 ;; esac
    [ "$slot" -gt 0 ] && [ "$slot" -le 128 ] || exit 2
    read_tip
    case "$role:$verb" in
        witness:READ)
            echo "P20 TIP $nonce $head"
            ;;
        witness:SEAL)
            serial=${head%%.*}
            if [ "$head" = "$arg" ] && [ "${new%%.*}" = "$((serial+1))" ]; then
                persist
                echo "P20 SEALED $nonce $head"
            else
                echo "P20 CONFLICT $nonce $head"
            fi
            ;;
        owner:CALL|standby:CALL)
            echo "P20 CALL $nonce $slot $boot $arg $head"
            read -r response same new
            [ "$same" = "$nonce" ]
            case "$response" in
                ACK) persist ;;
                DENY) ;;
                *) exit 2 ;;
            esac
            echo "P20 $response $nonce $head"
            ;;
        *) exit 2 ;;
    esac
done
sync
echo P20 COMPLETE
poweroff -f
