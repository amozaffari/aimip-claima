#!/bin/bash
# Probe 1: TCP between the two nodes of ONE Slurm job on MN5 ACC.
# The batch host (node A) starts a listener on node B through the job's own allocation
# (srun -w) and then connects to it by hostname and by IP.
#SBATCH --account=ehpc1164
#SBATCH --qos=acc_ehpc
#SBATCH --job-name=probe-two-node
#SBATCH --nodes=2
#SBATCH --ntasks=2
#SBATCH --ntasks-per-node=1
#SBATCH --gres=gpu:1
#SBATCH --cpus-per-task=1
#SBATCH --time=00:05:00
#SBATCH --output=/gpfs/projects/bsc32/%u/aimip-claima-probes/logs/%x-%j.out
set -uo pipefail
PORT=45678
DIR=/gpfs/projects/bsc32/$USER/aimip-claima-probes
echo "probe=two_node job=${SLURM_JOB_ID} batchhost=$(hostname) nodelist=${SLURM_JOB_NODELIST}"
command -v python3 >/dev/null || { echo "RESULT=FAIL no python3 on $(hostname)"; exit 0; }

# Node names from the allocation (srun, so no scontrol permission is needed)
mapfile -t NODES < <(srun --nodes=2 --ntasks=2 --ntasks-per-node=1 hostname | sort -u)
echo "nodes_found=${#NODES[@]} (${NODES[*]:-none})"
if [ "${#NODES[@]}" -lt 2 ]; then
  echo "RESULT=two_node FAIL could not list 2 nodes"
  exit 0
fi
A=${NODES[0]}
B=${NODES[1]}
echo "nodeA=$A nodeB=$B"
BIP=$(srun --nodes=1 --ntasks=1 -w "$B" bash -c "hostname -I | awk '{print \$1}'" 2>/dev/null | tail -1 | tr -d ' ')
echo "nodeB_ip=${BIP:-unknown}"

cat > "$DIR/probe_two_node_listener.py" <<'PY'
import socket, sys
port = int(sys.argv[1])
s = socket.socket()
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
s.bind(("0.0.0.0", port))
s.listen(1)
s.settimeout(120)
print("LISTENING on", socket.gethostname(), "port", port, flush=True)
try:
    c, a = s.accept()
    d = c.recv(64)
    c.sendall(b"PONG " + d)
    c.close()
    print("LISTENER_GOT", d, "from", a, flush=True)
except Exception as e:
    print("LISTENER_ERR", type(e).__name__, e, flush=True)
PY

srun --nodes=1 --ntasks=1 -w "$B" python3 "$DIR/probe_two_node_listener.py" "$PORT" &
LPID=$!
sleep 5

python3 - "$B" "${BIP:-$B}" "$PORT" <<'PY'
import socket, sys
host, ip, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
for label, target in (("hostname", host), ("ip", ip)):
    try:
        c = socket.create_connection((target, port), timeout=5)
        c.sendall(b"PING")
        got = c.recv(64)
        c.close()
        print("CONNECT_OK", label, target, got, flush=True)
    except Exception as e:
        print("CONNECT_FAIL", label, target, type(e).__name__, e, flush=True)
PY

wait "$LPID" 2>/dev/null
echo "RESULT=two_node DONE"
