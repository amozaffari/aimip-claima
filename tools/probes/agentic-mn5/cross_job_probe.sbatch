#!/bin/bash
# Probe 2: TCP between TWO SEPARATE Slurm jobs on MN5 ACC.
#   sbatch cross_job_probe.sbatch listen   writes its hostname/IP to a GPFS file and listens
#   sbatch cross_job_probe.sbatch connect  reads that file and tries TCP to hostname and IP
#SBATCH --account=ehpc1164
#SBATCH --qos=acc_ehpc
#SBATCH --job-name=probe-cross-job
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=20
#SBATCH --time=00:15:00
#SBATCH --output=/gpfs/projects/bsc32/%u/aimip-claima-probes/logs/%x-%j.out
set -uo pipefail
ROLE=${1:?usage: listen|connect}
PORT=45679
DIR=/gpfs/projects/bsc32/$USER/aimip-claima-probes
FILE=$DIR/crossjob.listener
mkdir -p "$DIR"
echo "probe=cross_job role=$ROLE job=${SLURM_JOB_ID} host=$(hostname) $(date -u +%FT%TZ)"
command -v python3 >/dev/null || { echo "RESULT=FAIL no python3 on $(hostname)"; exit 0; }

if [ "$ROLE" = "listen" ]; then
  rm -f "$FILE" "$FILE.tmp" "$DIR/crossjob.listener.log"
  cat > "$DIR/crossjob_listener.py" <<'PY'
import socket, sys
port = int(sys.argv[1])
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("0.0.0.0", port))
s.listen(1)
s.settimeout(720)
print("listening", flush=True)
try:
    c, a = s.accept()
    d = c.recv(64)
    c.sendall(b"PONG " + d)
    c.close()
    print("accepted", a, d, flush=True)
except Exception as e:
    print("no connection:", type(e).__name__, e, flush=True)
PY
  python3 "$DIR/crossjob_listener.py" "$PORT" > "$DIR/crossjob.listener.log" 2>&1 &
  LP=$!
  sleep 2
  IP=$(hostname -I | awk '{print $1}')
  printf 'host=%s\nip=%s\njob=%s\nport=%s\n' "$(hostname)" "${IP:-}" "${SLURM_JOB_ID}" "$PORT" > "$FILE.tmp"
  mv "$FILE.tmp" "$FILE"
  echo "listener_info:"
  cat "$FILE"
  wait "$LP" 2>/dev/null
  echo "listener_log:"
  cat "$DIR/crossjob.listener.log"
else
  for _ in $(seq 1 120); do [ -f "$FILE" ] && break; sleep 5; done
  if [ ! -f "$FILE" ]; then
    echo "CONNECT_FAIL no listener info file after 600s"
    exit 0
  fi
  # shellcheck disable=SC1090
  . "$FILE"
  echo "target host=$host ip=$ip port=$port job=$job"
  python3 - "$host" "$ip" "$port" <<'PY'
import socket, sys
host, ip, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
for label, target in (("hostname", host), ("ip", ip)):
    if not target:
        continue
    try:
        c = socket.create_connection((target, port), timeout=5)
        c.sendall(b"PING")
        got = c.recv(64)
        c.close()
        print("CONNECT_OK", label, target, got, flush=True)
    except Exception as e:
        print("CONNECT_FAIL", label, target, type(e).__name__, e, flush=True)
PY
fi
echo "RESULT=cross_job DONE"
