"""Numbers for the README, from the synthetic data in this repo only.

    python scripts/bench.py

Prints: pipeline run time on the example scan, gate accuracy on the labelled cases in
tests/test_gate_known_answers.py (including the two known gaps), and how many tokens it takes to
answer "did I apply to <company>?" by reading the ledger file versus calling `jobkit dedup`.
Tokens are estimated as characters / 4; that is a rule of thumb, not a tokenizer.
"""
from __future__ import annotations

import contextlib
import io
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from jobkit import bodyread, cli, config, gate  # noqa: E402
from jobkit.dedup import Dedup  # noqa: E402


def toks(text: str) -> int:
    return round(len(text) / 4)


def main() -> None:
    import test_gate_known_answers as t

    work = Path(tempfile.mkdtemp())
    try:
        (work / "config").mkdir()
        shutil.copy(ROOT / "config" / "settings.example.toml", work / "config" / "settings.example.toml")
        os.chdir(work)
        config.reset()
        s = config.load()
        with contextlib.redirect_stdout(io.StringIO()):
            cli.main(["init", "--example"])
        scan = s.scans_dir / "scan_example.csv"
        tg = s.scans_dir / "tg_example.txt"

        # 1. pipeline wall time (offline: no network, no sleeps)
        t0 = time.perf_counter()
        buf = io.StringIO()
        d = Dedup.from_settings(s)
        with contextlib.redirect_stdout(buf):
            cli.main(["triage", "--files", str(scan), str(tg),
                      "--label", "bench"])
        triage_s = time.perf_counter() - t0
        items = bodyread.parse_csv(str(scan))
        t0 = time.perf_counter()
        res = bodyread.run(items, s, d, "bench", offline=True, dry_run=True, out=lambda *_: None)
        read_s = time.perf_counter() - t0

        # 2. gate accuracy on the labelled cases
        cases = [(txt, want, None, "student") for txt, want in t.YEARS]
        cases += [(txt, want, None, "fulltime") for txt, want in t.GERMAN]
        cases += [(txt, want, title, "fulltime") for txt, want, title in t.OTHER]
        right = sum(gate.check(txt, s, title=title, track=trk).verdict == want for txt, want, title, trk in cases)
        gaps = len(t.XFAIL)
        total = len(cases) + gaps

        # 3. tokens to answer "did I apply to X?"
        ledger_text = s.ledger_path.read_text(encoding="utf-8")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cli.main(["dedup", "Acme Robotics"])
        print(f"triage + url log:           {triage_s * 1000:8.0f} ms  (15 URLs)")
        print(f"bodyread (offline):         {read_s * 1000:8.0f} ms  ({len(items)} scan rows, no triage -> "
              f"{ {v: sum(r['verdict'] == v for r in res) for v in sorted({r['verdict'] for r in res})} })")
        print(f"gate on labelled cases:     {right}/{len(cases)} right; {gaps} more known gaps -> "
              f"{right}/{total} = {right / total:.1%} overall")
        print(f"read ledger.csv to answer:  ~{toks(ledger_text)} tokens ({len(ledger_text)} chars, 48 rows)")
        print(f"`jobkit dedup` output:      ~{toks(buf.getvalue())} tokens ({len(buf.getvalue())} chars)")
    finally:
        os.chdir(ROOT)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
