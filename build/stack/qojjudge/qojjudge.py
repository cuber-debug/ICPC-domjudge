#!/home/accuber/.qojenv/.venv/bin/python
"""qojjudge -- judge DOMjudge team submissions on qoj.ac.

DOMjudge's team interface (http://localhost/team) is the UI: problems,
statements, submit, scoreboard.  The actual judging happens on qoj.ac, because
the contest's test data only exists there.  This daemon picks up submissions
from the DOMjudge database, forwards the source to QOJ, polls the verdict and
stores a completed judging so the team page shows the real result.

Usage:
    qojjudge.py            # daemon loop
    qojjudge.py --once     # handle at most one job, then exit
    qojjudge.py --migrate  # make sure every contest problem has a testcase
"""
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, "/opt/qojbridge")
sys.path.insert(0, "/opt/qojportal")  # portal copy is the up-to-date qojapi
import qojapi as Q

if not hasattr(Q, "verdict_map"):
    sys.stderr.write("qojapi is too old (no verdict_map); expected /opt/qojportal/qojapi.py\n")
    sys.exit(2)

def _cfg_value(key, default=None):
    try:
        import json as _j
        with open("/etc/qojmirror/config.json", encoding="utf-8") as _f:
            return _j.load(_f).get(key, default)
    except Exception:
        return default


DJ_CID = int(_cfg_value("cid", os.environ.get("DJ_CID", "2")))
QOJ_CID = int(_cfg_value("qoj_cid", os.environ.get("QOJ_CID", "4694")))
JUDGE_TIMEOUT = 180  # seconds before a pending submission is marked judge-failed
MYCNF = os.environ.get("DJ_MYCNF", "/opt/qojjudge/.my.cnf")
INTERVAL = float(os.environ.get("DJ_INTERVAL", "3"))
TIMEOUT = JUDGE_TIMEOUT
# This stack has no local judgehost: qojjudge is the only verdict producer.
# A short claim grace avoids racing DOMjudge's insert while keeping verdicts live.
STALE = int(os.environ.get("DJ_STALE", "3"))
POLL = float(os.environ.get("DJ_POLL", "6"))

# DOMjudge language id -> QOJ language string
LANG_MAP = {
    "cpp": "C++17",
    "c": "C11",
    "java": "Java17",
    "py3": "Python3",
    "py": "Python3",
}

# QOJ short code -> DOMjudge judging result (Judging entity accepts any string,
# the scoreboard only treats 'correct' as solved).
VERDICT_MAP = {
    "AC": "correct",
    "PC": "partially-correct",
    "WA": "wrong-answer",
    "TL": "timelimit",
    "TLE": "timelimit",
    "ML": "memory-limit",
    "MLE": "memory-limit",
    "OL": "output-limit",
    "OLE": "output-limit",
    "PE": "presentation-error",
    "RE": "run-error",
    "SE": "run-error",
    "IEL": "run-error",
    "CE": "compiler-error",
    "HACK": "wrong-answer",
    "SKIP": "too-late",
    "FAIL": "judge-failed",
    "UKE": "internal-error",
}


def norm_verdict(raw):
    """Normalise whatever QOJ shows; prefer the shared qojapi implementation."""
    fn = getattr(Q, "norm_code", None)
    if fn is not None:
        code = fn(raw)
        if code:
            return code
    t = re.sub(r"[^A-Za-z]", "", raw or "").upper()
    for key in VERDICT_MAP:
        if t.startswith(key):
            return key
    return ""


def log(msg):
    sys.stdout.write("%s %s\n" % (time.strftime("%H:%M:%S"), msg))
    sys.stdout.flush()


def esc(s):
    return str(s).replace("\\", "\\\\").replace("'", "\\'")


def query(sql):
    r = subprocess.run(
        ["mysql", "--defaults-file=" + MYCNF, "-N", "-B", "domjudge", "-e", sql],
        capture_output=True, text=True, timeout=180,
    )
    if r.returncode != 0:
        raise RuntimeError("mysql: " + (r.stderr or "").strip()[:400])
    return r.stdout


def row(sql):
    out = query(sql).strip()
    return out.split("\t") if out else []


def claim_job():
    """Return (judgingid, submitid, probid, langid) or None."""
    # 1. a judging row that exists but never completed (e.g. left over from an
    #    earlier attempt, or a submission made before this bridge was running)
    out = query(
        "SELECT j.judgingid, j.submitid, s.probid, s.langid FROM judging j "
        "JOIN submission s ON s.submitid=j.submitid "
        "WHERE j.cid=%d AND j.valid=1 AND j.result IS NULL AND j.judge_completely=0 "
        "AND (j.starttime IS NULL OR j.starttime < UNIX_TIMESTAMP()-%d) "
        "ORDER BY j.judgingid LIMIT 1;" % (DJ_CID, STALE)
    ).strip()
    if out:
        jid, submitid, probid, langid = out.split("\t")
        query("UPDATE judging SET starttime=UNIX_TIMESTAMP() WHERE judgingid=%s;" % int(jid))
        query(
            "UPDATE scorecache sc JOIN submission s ON s.submitid=%d "
            "SET sc.pending_public=1, sc.pending_restricted=1 "
            "WHERE sc.cid=%d AND sc.teamid=s.teamid AND sc.probid=s.probid;"
            % (int(submitid), DJ_CID)
        )
        return int(jid), int(submitid), int(probid), langid.strip()

    # 2. a submission that has no judging row yet
    out = query(
        "SELECT s.submitid, s.probid, s.langid FROM submission s "
        "LEFT JOIN judging j ON j.submitid=s.submitid "
        "WHERE s.cid=%d AND s.valid=1 AND j.judgingid IS NULL "
        "ORDER BY s.submitid LIMIT 1;" % DJ_CID
    ).strip()
    if not out:
        return None
    submitid, probid, langid = out.split("\t")
    try:
        new = query(
            "INSERT INTO judging (cid, submitid, starttime, valid, judge_completely, seen, verified, uuid) "
            "VALUES (%d, %d, UNIX_TIMESTAMP(), 1, 0, 0, 0, UUID()); SELECT LAST_INSERT_ID();"
            % (DJ_CID, int(submitid))
        ).strip()
    except RuntimeError as exc:
        # Reseeding wipes the board while this loop is running; the submission
        # we picked a moment ago can be gone by the time we claim it, and the
        # judging.submitid foreign key then fails with 1452.  Dropping the round
        # is the correct answer: the row it wanted to judge no longer exists.
        if "1452" in str(exc) or "foreign key" in str(exc).lower():
            log("submission %s vanished before judging (reseed running), skipped" % submitid)
            return None
        raise
    # DOMjudge scoreboards read scorecache. Mark both views pending as soon as
    # the bridge claims the submission; finish() recomputes the final values.
    query(
        "UPDATE scorecache sc JOIN submission s ON s.submitid=%d "
        "SET sc.pending_public=1, sc.pending_restricted=1 "
        "WHERE sc.cid=%d AND sc.teamid=s.teamid AND sc.probid=s.probid;"
        % (int(submitid), DJ_CID)
    )
    return int(new.split("\n")[-1]), int(submitid), int(probid), langid.strip()


def finish(jid, probid, result, sid, raw):
    note = "Judged on qoj.ac (submission #%s, verdict %s)" % (sid, raw or "?")
    tcs = [t.strip() for t in query(
        "SELECT testcaseid FROM testcase WHERE probid=%d AND deleted=0 ORDER BY ranknumber;" % probid
    ).split() if t.strip()]
    for tc in tcs:
        try:
            query(
                "REPLACE INTO judging_run (judgingid, testcaseid, runresult, runtime, endtime) "
                "VALUES (%d, %d, '%s', 0, UNIX_TIMESTAMP());" % (jid, int(tc), result)
            )
        except Exception as e:  # a run row must never discard a real verdict
            log("judging_run warn (jid=%s tc=%s): %s" % (jid, tc, e))
    query(
        "UPDATE judging SET endtime=UNIX_TIMESTAMP(), result='%s', judge_completely=1, "
        "output_compile='%s' WHERE judgingid=%d;" % (result, esc(note), jid)
    )
    _recompute(DJ_CID)


def fail(jid, msg):
    log("fail judging %s: %s" % (jid, msg))
    query(
        "UPDATE judging SET endtime=UNIX_TIMESTAMP(), result='run-error', judge_completely=1, "
        "output_compile='%s' WHERE judgingid=%d;" % (esc("QOJ bridge error: " + msg), jid)
    )
    # Without this the scorecache keeps pending_public=1 and the row looks like a
    # submission the bridge is still working on: the page then refreshes every
    # two seconds forever instead of showing the error.
    try:
        _recompute(DJ_CID)
    except Exception as e:
        log("recompute after fail (jid=%s): %s" % (jid, e))


_QOJ_PROBLEM_MAP = None


def qoj_problem_map():
    """Current contest letter -> QOJ problem id, cached for bridge fallback."""
    global _QOJ_PROBLEM_MAP
    if _QOJ_PROBLEM_MAP is None:
        session = Q.session()
        contest = Q.fetch_contest(session, QOJ_CID)
        _QOJ_PROBLEM_MAP = {
            str(item["letter"]).upper(): int(item["pid"])
            for item in Q.parse_contest(contest, QOJ_CID)
            if item.get("letter") and item.get("pid")
        }
        if not _QOJ_PROBLEM_MAP:
            raise RuntimeError("could not read QOJ contest problem list")
    return _QOJ_PROBLEM_MAP


def qoj_problem_id(probid):
    """Prefer externalid; recover old letter-only DOMjudge problems safely."""
    ext = row("SELECT externalid FROM problem WHERE probid=%d;" % probid)
    ext = ext[0] if ext else ""
    match = re.search(r"(\\d+)\\s*$", ext)
    if match:
        return int(match.group(1))
    short = row("SELECT shortname FROM contestproblem WHERE cid=%d AND probid=%d LIMIT 1;"
                % (DJ_CID, probid))
    letter = (short[0] if short else "").strip().upper()
    pid = qoj_problem_map().get(letter)
    if not pid:
        raise RuntimeError("problem %d has no QOJ problem id (externalid=%r, letter=%r)"
                           % (probid, ext, letter))
    log("recovered qoj problem mapping: DOMjudge %s -> qoj %d (externalid=%r)"
        % (letter, pid, ext))
    return pid


def judge(jid, submitid, probid, langid):
    src = query(
        "SELECT HEX(sourcecode) FROM submission_file WHERE submitid=%d "
        "ORDER BY ranknumber LIMIT 1;" % submitid
    ).strip()
    if not src:
        fail(jid, "no source file for submission %d" % submitid)
        return
    try:
        code = bytes.fromhex(src.split("\t")[0]).decode("utf-8", "replace")
    except ValueError:
        fail(jid, "could not read source of submission %d" % submitid)
        return

    try:
        pid = qoj_problem_id(probid)
    except Exception as exc:
        fail(jid, str(exc))
        return

    lang = LANG_MAP.get(langid)
    if not lang:
        fail(jid, "language %r is not enabled for QOJ judging" % langid)
        return

    log("judging submission %d (problem %d -> qoj %d, %s)" % (submitid, probid, pid, lang))
    s = Q.session()
    sid = Q.submit(s, QOJ_CID, pid, code, lang)
    log("submission %d -> qoj #%s" % (submitid, sid))

    deadline = time.time() + TIMEOUT
    started = time.time()
    raw = ""
    while time.time() < deadline:
        # Adaptive verdict polling: most qoj.ac verdicts land within ~15s, so
        # poll 1s up front (fast verdict = fast scoreboard), 3s through the
        # first minute, then settle to POLL for the long tail.
        elapsed = time.time() - started
        if elapsed < 15:
            wait = 1
        elif elapsed < 60:
            wait = 3
        else:
            wait = POLL
        time.sleep(wait)
        try:
            vm = Q.verdict_map(s, QOJ_CID)
        except Exception as exc:  # cloudflare / network hiccup: rebuild session
            log("verdict_map failed (%s); rebuilding session" % exc)
            try:
                s = Q.session()
            except Exception:
                pass
            continue
        got = vm.get(int(sid))
        if got and got[0]:
            raw = got[0]
            break

    code = norm_verdict(raw)
    if not code:
        # the qoj judge did not answer within JUDGE_TIMEOUT: stop leaving the
        # row in "judging" forever, mark it failed with the reason attached.
        log("submission %d: no verdict within %ss (raw=%r) -> judge-failed"
            % (submitid, TIMEOUT, raw))
        finish(jid, probid, "judge-failed", sid,
               "no verdict from qoj.ac within %ss" % TIMEOUT)
        return
    result = VERDICT_MAP[code]
    finish(jid, probid, result, sid, raw)
    log("submission %d judged: %s -> %s (%s)" % (submitid, raw, result, code))


def migrate():
    n = query(
        "INSERT INTO testcase (probid, ranknumber, description, sample, deleted, md5sum_input, md5sum_output) "
        "SELECT cp.probid, 1, 'Judged on qoj.ac', 0, 0, MD5(''), MD5('') FROM contestproblem cp "
        "WHERE cp.cid=%d AND NOT EXISTS (SELECT 1 FROM testcase t WHERE t.probid=cp.probid);"
        "UPDATE testcase SET md5sum_input=MD5(''), md5sum_output=MD5('') "
        "WHERE md5sum_input IS NULL OR md5sum_output IS NULL;"
        "SELECT ROW_COUNT();" % DJ_CID
    ).strip()
    log("testcase migration: %s row(s) touched" % n.split("\n")[-1])



def _penalty_seconds():
    """The source's penalty value, falling back to the ICPC default of 20 min.

    qojconsole.recompute_cache() reads xcp_meta.penalty for the same template;
    a hardcoded 1200 here let the team page's own-verdict recompute disagree
    with the mirrored board about every wrong-try penalty."""
    value = _cfg_value("penalty_seconds", None)
    if value is None:
        try:
            out = query(
                "SELECT penalty FROM xcp_meta ORDER BY fetched_at DESC LIMIT 1;"
            ).strip()
            if out:
                value = int(out.split("\t")[0])
        except Exception:  # noqa: BLE001  missing table is not fatal
            value = None
    try:
        return int(value)
    except (TypeError, ValueError):
        return 1200


def _recompute(cid):
    """本队判完之后立刻重算缓存，团队页马上能看到分数。"""
    try:
        tpl = open("/opt/qojmirror/recompute.sql.tpl", encoding="utf-8").read()
        result = subprocess.run(["sudo", "-n", "/usr/bin/mysql", "domjudge"],
                                input=tpl.format(cid=int(cid),
                                                 penalty=_penalty_seconds()).encode(),
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False)
        if result.returncode:
            log("recompute FAILED (%d): %s" %
                (result.returncode, result.stdout.decode(errors="replace").strip()))
    except Exception as exc:  # noqa: BLE001
        log("recompute exception: %s" % exc)


def main():
    if "--migrate" in sys.argv:
        migrate()
        return
    once = "--once" in sys.argv
    # DOMjudge refuses a submission for a problem without test data ("No testcases
    # set for problem N"), and the imported QOJ problems have none: judging happens
    # on qoj.ac, so a placeholder row is enough.  Migrating on every start keeps a
    # freshly imported contest submittable without a manual step.
    try:
        migrate()
    except Exception as exc:  # noqa: BLE001
        log("migrate failed: %s" % exc)
    log("qojjudge started: domjudge contest %d -> qoj contest %d" % (DJ_CID, QOJ_CID))
    while True:
        try:
            job = claim_job()
        except Exception as exc:
            log("claim failed: %s" % exc)
            job = None
        if job is None:
            if once:
                log("nothing to judge")
                return
            time.sleep(INTERVAL)
            continue
        try:
            judge(*job)
        except Exception as exc:
            try:
                fail(job[0], str(exc))
            except Exception:
                log("could not record failure for judging %s" % job[0])
        if once:
            return


if __name__ == "__main__":
    main()
