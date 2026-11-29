"""Minimal plugin used by tests/test_plugin_rpc.py. Its handlers write junk to stdout on
purpose, the way PyTorch, tqdm and MLX do, to prove it cannot corrupt the protocol."""
import os
import sys
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(_ROOT, "Resources", "plugins", "sdk"))

import plugin_rpc as rpc  # noqa: E402


def echo(params, job):
    print("noise via print")              # Python-level stdout
    os.write(1, b"noise via fd 1\n")      # native-level stdout
    job.progress("echo", 0.5, "halfway")
    return {"echo": params.get("value")}


def slow(params, job):
    for _ in range(200):
        job.check()
        time.sleep(0.05)
    return {"done": True}


def fail(params, job):
    raise RuntimeError("deliberate failure\nwith a second line")


def main() -> int:
    proto = rpc.claim_stdout()
    handlers = {"test.echo": echo, "test.slow": slow, "test.fail": fail}
    if len(sys.argv) > 2 and sys.argv[1] == "echo":
        return rpc.run_once(proto, echo, {"value": sys.argv[2]})
    info = {"id": "fixture", "version": "0.0.1", "capabilities": sorted(handlers)}
    return rpc.Server(proto, info, handlers).run()


if __name__ == "__main__":
    sys.exit(main())
