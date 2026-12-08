#!/usr/bin/env python3
"""Release XCPC.io runs only when their configured local replay time is due."""
import datetime as dt
import json
import sys
import time

sys.path.insert(0, '/opt/qojmirror')
import xcpcio

CONFIG = '/etc/qojmirror/config.json'

def main():
    cfg = json.load(open(CONFIG, encoding='utf-8'))
    # A freshly installed package has no selected event.  Its enabled timer must
    # remain quiet until Settings saves an XCPC.io source, not mark each minute failed.
    if cfg.get('source_kind') == 'disabled':
        print('replay idle: no XCPC.io event configured')
        return
    if cfg.get('source_kind') != 'xcpcio':
        raise SystemExit('qojreplay refuses non-xcpcio source_kind')
    for key in ('cid', 'xcp_cid', 'official_url', 'start'):
        if not cfg.get(key):
            raise SystemExit('missing config key: ' + key)
    # Settings starts a potentially slow QOJ statement import in the background.
    # Never let the minute timer inject old/new XCPC runs into its placeholder -
    # but a contest that already carries its problems is not a placeholder any
    # more, even when initialized_for was never stamped on an older guest.
    if int(cfg.get('initialized_for') or 0) != int(cfg.get('qoj_cid') or 0):
        # ``initializing_for`` is a transactional fence written before the
        # statement importer starts. A placeholder can gain its problems before
        # qojswitch stamps initialized_for; allowing it here lets the minute
        # timer seed an old board into a new contest during that hand-off.
        if cfg.get('initializing_for'):
            print('replay waiting: QOJ import is still initializing '
                  '(initialized_for=%r qoj_cid=%r, initializing_for=%r)' %
                  (cfg.get('initialized_for'), cfg.get('qoj_cid'), cfg.get('initializing_for')))
            return
        try:
            con = xcpcio.conn()
            with con.cursor() as cur:
                cur.execute('SELECT COUNT(*) FROM contestproblem WHERE cid=%s', (int(cfg['cid']),))
                problems = int(cur.fetchone()[0])
            con.close()
        except Exception as exc:  # noqa: BLE001
            problems = 0
            print('replay: could not read the problem list: %s' % exc)
        if problems <= 0:
            print('replay waiting: QOJ import is not ready (initialized_for=%r qoj_cid=%r, cid %s has no problems)'
                  % (cfg.get('initialized_for'), cfg.get('qoj_cid'), cfg.get('cid')))
            return
        print('replay: initialized_for=%r differs from qoj_cid=%r, but cid %s already has %d problems - continuing'
              % (cfg.get('initialized_for'), cfg.get('qoj_cid'), cfg.get('cid'), problems))
    # The contest row is the single source of truth for the clock.  Anchoring to
    # cfg['start'] alone let a saved-started contest keep runs pushed against the
    # previous start, and every solve on the board turned negative.
    try:
        con = xcpcio.conn()
        with con.cursor() as cur:
            cur.execute('SELECT UNIX_TIMESTAMP(FROM_UNIXTIME(starttime)) FROM contest WHERE cid=%s',
                        (int(cfg['cid']),))
            row = cur.fetchone()
        con.close()
        start = float(row[0]) if row and row[0] is not None else None
    except Exception as exc:  # noqa: BLE001
        start = None
        print('replay: could not read the contest clock: %s' % exc)
    if start is None:
        start = dt.datetime.fromisoformat(cfg['start']).timestamp()
    xcpcio.ensure_tables()
    # A board that only shows the first ten minutes looks broken: the official
    # ranking is reference material, so replay_all seeds the whole event at once
    # onto the local contest clock.  Set replay_all=false to grow it live.
    due = not bool(cfg.get('replay_all'))
    if not due:
        # The whole ranking is seeded at once, so the local contest has to look
        # like it just finished: anchoring the replay to "now" puts source
        # submissions at minutes 200 while the header clock still shows 0:20,
        # which reads as a broken board.  Back-date the start by one duration
        # and leave a practice window open after the official end.
        window = int((cfg.get('duration_min') or 300)) * 60
        # Leave a short practice tail on the clock but keep the window exactly as
        # long as the configured duration: the old practice_s=4h stretched a
        # 310-minute contest to 551 minutes, so the header disagreed with the
        # length the operator asked for and every redeploy moved it again.
        # A contest should open with its full clock; the seeded rows keep their
        # official minutes because they are stored as start + ms.  A start that
        # is still in the future must be left alone, and a start that is already
        # running must not be moved either - only a window that has run out is
        # re-anchored.
        now = time.time()
        if now >= start and now - start >= window - 60:
            start = now - 60
            try:
                xcpcio.set_contest_window(int(cfg['cid']), start, window,
                                          int(cfg.get('frozen_s') or 3600),
                                          practice_s=0)
            except Exception as exc:  # noqa: BLE001
                print('replay: could not move contest window: %s' % exc)
            print('replay: back-dated contest %s to %s' % (cfg['cid'], time.strftime('%F %T', time.localtime(start))))
    try:
        xcpcio.fetch_both(cfg['official_url'], cfg['xcp_cid'])
    except Exception as exc:  # noqa: BLE001
        print('replay: registry unreachable (%s: %s); using stored runs' %
              (type(exc).__name__, exc))
    made = xcpcio.push(cfg['xcp_cid'], int(cfg['cid']), due_start=start, due=due)
    print('replay complete: inserted=%d now=%s' % (made, time.strftime('%F %T')))
    # Nothing released is a real failure: either the timer ran before the source
    # was cached, or the cache was emptied while board-data was unreachable.
    # Saying so loudly beats leaving a contest with an empty scoreboard.
    if made == 0:
        cached = 0
        try:
            con = xcpcio.conn()
            with con.cursor() as cur:
                cur.execute('SELECT COUNT(*) FROM xcp_run WHERE cid=%s', (cfg['xcp_cid'],))
                cached = int(cur.fetchone()[0])
            con.close()
        except Exception as exc:  # noqa: BLE001
            print('replay: could not read the run cache: %s' % exc)
        if cached == 0:
            raise SystemExit('replay failed: no cached runs for %s - pull the source first'
                             % cfg['xcp_cid'])

if __name__ == '__main__':
    main()
