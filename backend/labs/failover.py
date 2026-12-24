"""Replication, failover and point-in-time-recovery laboratory. Creates and destroys its OWN
throw-away clusters in a temporary directory; it never touches the application database.

    python -m labs.failover            # needs PostgreSQL server binaries; not as root

Automatic failover is NOT demonstrated: promotion here is a command. Running that safely
without a human needs consensus and fencing (for example Patroni with etcd), otherwise a paused
primary can come back and accept writes: split brain.
"""

import glob
import json
import os
import queue
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import psycopg

BIN = Path(os.environ.get("PG_BIN") or sorted(glob.glob("/usr/lib/postgresql/*/bin"))[-1])


LINK_DELAY_S = 0.02  # the same link for both modes, so the comparison is fair


class Node:
    def __init__(self, root: Path, name: str, port: int):
        self.dir, self.port, self.name, self.root = root / name, port, name, root

    def sh(self, prog: str, *a: str) -> None:
        r = subprocess.run([str(BIN / prog), *a], capture_output=True, text=True)
        if r.returncode:
            log = self.root / f"{self.name}.log"
            raise RuntimeError(f"{prog} failed: {r.stderr[-500:]}\n{log.read_text()[-1500:] if log.exists() else ''}")

    def conf(self, **kw) -> None:
        with open(self.dir / "postgresql.auto.conf", "a") as f:
            f.writelines(f"{k} = '{v}'\n" for k, v in kw.items())

    def start(self) -> None:
        # log to a file: inheriting our pipe would make subprocess.run wait for the server itself
        self.sh("pg_ctl", "-D", str(self.dir), "-l", str(self.root / f"{self.name}.log"), "-w", "-t", "30", "start")

    def stop(self) -> None:
        if (self.dir / "postmaster.pid").exists():
            subprocess.run([str(BIN / "pg_ctl"), "-D", str(self.dir), "-m", "immediate", "stop"], capture_output=True)

    def crash(self) -> None:
        """SIGKILL every process: no shutdown checkpoint, no goodbye to the replicas."""
        pid = int((self.dir / "postmaster.pid").read_text().split()[0])
        kids = subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split()
        for p in [pid, *map(int, kids)]:
            try:
                os.kill(p, signal.SIGKILL)
            except ProcessLookupError:
                pass

    def dsn(self) -> str:
        return f"host=127.0.0.1 port={self.port} user=postgres dbname=postgres connect_timeout=1"

    def q(self, sql: str, *a):
        with psycopg.connect(self.dsn(), autocommit=True) as c:
            cur = c.execute(sql, a or None)
            return cur.fetchone()[0] if cur.description else None

    def base_from(self, src: "Node") -> None:
        self.sh("pg_basebackup", "-D", str(self.dir), "-R", "-X", "stream", "-c", "fast", "-d", f"host=127.0.0.1 port={src.port} user=postgres application_name={self.name}")
        self.conf(port=self.port, synchronous_standby_names="")


class SlowLink:
    """TCP proxy between primary and replicas. Holds every byte for `delay` seconds, and loses
    whatever is in flight when cut, as a real network does when a machine dies."""

    def __init__(self, port: int, to: int, delay: float):
        self.to, self.delay, self.up, self.socks = to, delay, True, []
        self.srv = socket.create_server(("127.0.0.1", port))
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self) -> None:
        while self.up:
            try:
                a, _ = self.srv.accept()
            except OSError:
                return  # cut
            try:
                b = socket.create_connection(("127.0.0.1", self.to), 1)
            except OSError:
                a.close()
                continue
            b.settimeout(None)  # the 1 s above is for connecting; an idle link must stay up
            self.socks += [a, b]
            for src, dst, d in ((a, b, 0.0), (b, a, self.delay)):
                q: queue.Queue = queue.Queue()
                threading.Thread(target=self._read, args=(src, q), daemon=True).start()
                threading.Thread(target=self._write, args=(dst, q, d), daemon=True).start()

    def _read(self, src, q) -> None:
        try:
            while data := src.recv(65536):
                q.put((time.perf_counter(), data))
        except OSError:
            pass
        q.put(None)

    def _write(self, dst, q, d) -> None:
        while (item := q.get()) and self.up:
            time.sleep(max(0.0, item[0] + d - time.perf_counter()))
            if not self.up:
                return
            try:
                dst.sendall(item[1])
            except OSError:
                break
        try:  # one side ended: tell the other, never leave a half-open link
            dst.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def cut(self) -> None:
        self.up = False
        for s in [self.srv, *self.socks]:
            try:
                s.close()
            except OSError:
                pass


def primary(root: Path, port: int) -> Node:
    n = Node(root, f"primary{port}", port)
    n.sh("initdb", "-D", str(n.dir), "-A", "trust", "-U", "postgres")
    (root / "wal").mkdir(exist_ok=True)
    n.conf(port=port, listen_addresses="127.0.0.1", unix_socket_directories="", shared_buffers="64MB", wal_level="replica", archive_mode="on", archive_command=f"test ! -f {root}/wal/%f && cp %p {root}/wal/%f")
    n.start()
    n.q("CREATE TABLE reservation (id int PRIMARY KEY, at timestamptz DEFAULT clock_timestamp())")
    return n


def wait_for(check, what: str, timeout: float = 20) -> None:
    end = time.time() + timeout
    while not check():
        if time.time() > end:
            raise TimeoutError(f"timed out waiting for {what}")
        time.sleep(0.02)


def failover(root: Path, sync: bool, port: int) -> dict:
    p = primary(root, port)
    r1, r2 = Node(root, f"r{port + 1}", port + 1), Node(root, f"r{port + 2}", port + 2)
    link = SlowLink(port + 5, port, LINK_DELAY_S)
    for r in (r1, r2):
        r.base_from(p)
        r.conf(primary_conninfo=f"host=127.0.0.1 port={port + 5} user=postgres application_name={r.name}")
        r.start()
    wait_for(lambda: p.q("SELECT count(*) FROM pg_stat_replication WHERE state='streaming'") == 2, "both replicas streaming")
    if sync:  # ANY 1 of 2: with a single standby, losing it would freeze every commit
        p.q(f"ALTER SYSTEM SET synchronous_standby_names = 'ANY 1 ({r1.name},{r2.name})'")
        p.q("SELECT pg_reload_conf()")
        wait_for(lambda: p.q("SELECT count(*) FROM pg_stat_replication WHERE sync_state='quorum'") == 2, "synchronous quorum")

    # A stale read, made visible on purpose by pausing replay on r1.
    r1.q("SELECT pg_wal_replay_pause()")
    p.q("INSERT INTO reservation VALUES (-1)")
    stale = r1.q("SELECT count(*) FROM reservation WHERE id=-1")
    r1.q("SELECT pg_wal_replay_resume()")
    t0 = time.perf_counter()
    while not r1.q("SELECT count(*) FROM reservation WHERE id=-1"):
        time.sleep(0.002)
    catch_up = (time.perf_counter() - t0) * 1000

    acked: list[int] = []
    lat: list[float] = []
    target, stop, down_at, up_at = [p], threading.Event(), [0.0], [0.0]

    def client() -> None:
        """An application that keeps writing and reconnects to whatever `target` says."""
        i, conn, conn_to = 0, None, None
        while not stop.is_set():
            try:
                if conn is None:
                    conn_to = target[0]
                    conn = psycopg.connect(conn_to.dsn(), autocommit=True)
                i += 1
                t = time.perf_counter()
                conn.execute("INSERT INTO reservation (id) VALUES (%s)", (i,))
                acked.append(i)
                lat.append((time.perf_counter() - t) * 1000)
                if target[0] is not p and conn_to is target[0] and not up_at[0]:
                    up_at[0] = time.perf_counter()
            except psycopg.Error:
                conn = None
                time.sleep(0.02)

    th = threading.Thread(target=client)
    th.start()
    time.sleep(2)
    p.crash()
    link.cut()
    down_at[0] = time.perf_counter()  # only now is the primary certainly gone
    time.sleep(0.02)
    before = len(acked)
    while True:  # detection: three failed health checks in a row, 100 ms apart
        fails = 0
        for _ in range(3):
            try:
                p.q("SELECT 1")
            except psycopg.Error:
                fails += 1
            time.sleep(0.1)
        if fails == 3:
            break
    # Promote whichever replica received the most WAL: only that one is certain to have every synced commit.
    time.sleep(0.2)
    lsn = {r: r.q("SELECT pg_wal_lsn_diff(pg_last_wal_receive_lsn(),'0/0')") for r in (r1, r2)}
    new = max(lsn, key=lsn.get)
    new.q("SELECT pg_promote(true, 30)")
    target[0] = new
    deadline = time.time() + 30
    while not up_at[0]:
        assert time.time() < deadline, 'client never reconnected'
        time.sleep(0.01)
    time.sleep(0.5)
    stop.set()
    th.join()
    with psycopg.connect(new.dsn()) as c:
        have = {r[0] for r in c.execute("SELECT id FROM reservation")}
    lost = [i for i in acked[:before] if i not in have]
    for n in (r1, r2):
        n.stop()
    lat = sorted(lat[:before])
    if sync:
        assert not lost, 'a synchronously replicated commit was lost'
    return {"mode": "synchronous ANY 1 of 2" if sync else "asynchronous", "link_delay_ms": LINK_DELAY_S * 1000, "commits_acknowledged_before_crash": before, "acknowledged_then_lost": len(lost),
            "outage_seen_by_client_s": round(up_at[0] - down_at[0], 2), "commit_ms_p50": round(lat[len(lat) // 2], 2), "stale_read_on_paused_replica": stale == 0, "catch_up_ms": round(catch_up, 1)}  # fmt: skip


def pitr(root: Path, port: int) -> dict:
    """Someone deletes every reservation. Restore to the moment before."""
    p = primary(root, port)
    p.q("INSERT INTO reservation SELECT generate_series(1,200000)")
    t0 = time.perf_counter()
    r = Node(root, "restored", port + 1)
    r.sh("pg_basebackup", "-D", str(r.dir), "-X", "none", "-c", "fast", "-d", p.dsn())
    r.sh("pg_verifybackup", "-n", str(r.dir))
    backup_s = time.perf_counter() - t0
    p.q("INSERT INTO reservation SELECT generate_series(200001,250000)")  # after the backup: exists only in WAL
    time.sleep(0.05)
    moment = p.q("SELECT clock_timestamp()::text")
    time.sleep(0.05)
    p.q("DELETE FROM reservation")
    seg = p.q("SELECT pg_walfile_name(pg_current_wal_lsn())")
    p.q("SELECT pg_switch_wal()")
    while not (root / "wal" / seg).exists():
        time.sleep(0.05)
    p.stop()
    t0 = time.perf_counter()
    (r.dir / "recovery.signal").touch()
    r.conf(port=port + 1, restore_command=f"cp {root}/wal/%f %p", recovery_target_time=moment, recovery_target_action="promote", archive_mode="off")
    r.start()
    while r.q("SELECT pg_is_in_recovery()"):
        time.sleep(0.02)
    n = r.q("SELECT count(*) FROM reservation")
    r.stop()
    return {"mode": "point-in-time recovery", "rows_expected": 250000, "rows_restored": n, "backup_s": round(backup_s, 2), "restore_s": round(time.perf_counter() - t0, 2)}


# Ports stay below 32768: Linux hands out higher ones to outgoing connections, which then clash at random.
def main() -> None:
    root = Path(tempfile.mkdtemp(prefix="bn-failover-"))
    try:
        for name, fn in (("a", lambda d: failover(d, False, 15410)), ("b", lambda d: failover(d, True, 15420)), ("c", lambda d: pitr(d, 15430))):
            (root / name).mkdir()
            print(json.dumps(fn(root / name)), flush=True)
    finally:
        for pid in root.glob("*/*/postmaster.pid"):
            subprocess.run([str(BIN / "pg_ctl"), "-D", str(pid.parent), "-m", "immediate", "stop"], capture_output=True)
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    main()
