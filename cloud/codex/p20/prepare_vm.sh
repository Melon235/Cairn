#!/usr/bin/env bash
# Public packages only. The image must already exist locally. No run or model endpoint.
set +x
set -euo pipefail
umask 077
ulimit -c 0
cd /workspace/Cairn
[[ $# == 1 && -z ${GITHUB_ACTIONS:-} && $(id -u):$(id -g) == 1000:1000 ]]
base=/workspace/cairn-progress/P20/D
mkdir -p "$base"
[[ -d $base && $(realpath "$base") == "$base" && -O $base && $(stat -c %a "$base") == 700 ]]
clean=(env -i PATH=/usr/local/bin:/usr/bin:/bin HOME=/tmp LANG=C.UTF-8)
engine=("${clean[@]}" /usr/local/bin/docker --host=unix:///var/run/docker.sock)
verify() {
    "${clean[@]}" .venv/bin/python -B -m cloud.codex.p20.recovery.artifacts "$1"
}
if [[ $1 == verify ]]; then
    verify all
    exit
fi
image=postgres:17.8-alpine
[[ $("${engine[@]}" image inspect -f '{{.Id}}' "$image") == sha256:86b2714af70f2db20155c8111faf54dcd64010136c1320fa2fc7243ba1b0154c ]]
[[ $("${engine[@]}" image inspect -f '{{json .RepoDigests}}' "$image") == *postgres@sha256:3430fe182f5065a6ea505c3d432d2c7fff18fbab954df8f277c1dbf4c70124af* ]]
base_run=("${engine[@]}" run --rm --pull=never --cap-drop ALL --security-opt no-new-privileges --user 1000:1000 --read-only)
case "$1" in
    fetch)
        mkdir "$base/packages"
        "${base_run[@]}" --mount type=bind,src="$base/packages",dst=/packages \
            --tmpfs /var/cache/apk:rw,nosuid,noexec,size=50m \
            --mount type=bind,src=/etc/ssl/certs/ca-certificates.crt,dst=/etc/ssl/certs/ca-certificates.crt,readonly \
            --entrypoint /sbin/apk "$image" --no-cache --no-progress fetch --recursive --output /packages \
            qemu-system-x86_64=10.1.5-r0 linux-virt=6.18.71-r0 busybox-static=1.37.0-r34
        verify apk
        ;;
    extract)
        verify apk
        mkdir "$base/linux"
        "${base_run[@]}" --network none --mount type=bind,src="$base/packages",dst=/packages,readonly \
            --mount type=bind,src="$base/linux",dst=/stage --entrypoint /bin/sh "$image" -ec '
            umask 022
            /sbin/apk --no-cache --no-network verify /packages/*.apk > /dev/null
            /sbin/apk --no-cache --no-network extract --no-chown --destination /stage /packages/*.apk'
        set -C
        "${base_run[@]}" --network none --entrypoint /bin/sh "$image" -ec 'cd /
set -- usr/local/bin/postgres usr/local/bin/initdb usr/local/bin/pg_ctl usr/local/bin/pg_dump usr/local/bin/pg_restore usr/local/lib/postgresql/*.so usr/local/share/postgresql usr/share/zoneinfo/UTC usr/share/icu
libs=$(for name in "$@"; do
    case "$name" in usr/local/bin/*) ldd "$name" ;; esac
done | awk "{print \$3}" | grep "^/" | sed "s!^/!!" | sort -u)
test -n "$libs"
tar chf - "$@" $libs' > "$base/pg-runtime.tar"
        verify all
        ;;
    *) exit 2 ;;
esac
