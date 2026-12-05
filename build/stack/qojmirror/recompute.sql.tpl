SET @s := (SELECT starttime FROM contest WHERE cid={cid});
-- Build cache rows only for teams enrolled in this contest.
INSERT IGNORE INTO scorecache (cid,teamid,probid,submissions_restricted,pending_restricted,solvetime_restricted,is_correct_restricted,submissions_public,pending_public,solvetime_public,is_correct_public,is_first_to_solve)
SELECT {cid}, ct.teamid, cp.probid, 0,0,0,0,0,0,0,0,0
FROM contestteam ct JOIN contestproblem cp ON cp.cid={cid}
WHERE ct.cid={cid};
INSERT IGNORE INTO rankcache (cid,teamid,points_restricted,totaltime_restricted,points_public,totaltime_public)
SELECT {cid}, ct.teamid, 0,0,0,0 FROM contestteam ct WHERE ct.cid={cid};
-- Clear old scores before replaying the complete source snapshot.
UPDATE scorecache SET submissions_public=0, submissions_restricted=0, pending_public=0, pending_restricted=0,
       is_correct_public=0, is_correct_restricted=0, solvetime_public=0, solvetime_restricted=0 WHERE cid={cid};
UPDATE rankcache SET points_public=0, points_restricted=0, totaltime_public=0, totaltime_restricted=0 WHERE cid={cid};
DROP TEMPORARY TABLE IF EXISTS _runs;
CREATE TEMPORARY TABLE _runs AS
SELECT s.submitid, s.teamid, s.probid, j.result,
       -- The stored submittime is already in the local window, for replayed
       -- runs as well as for the player's own, so every solve time is just its
       -- distance from the start.  (The tail of externalid is the *source*
       -- timestamp: seconds on 2019 boards, milliseconds on newer ones.)
       ROUND((s.submittime - @s) * 1000) AS ms
FROM submission s JOIN judging j ON j.submitid=s.submitid
WHERE s.cid={cid} AND j.valid=1 AND j.result IS NOT NULL;
DROP TEMPORARY TABLE IF EXISTS _first;
CREATE TEMPORARY TABLE _first AS
SELECT teamid, probid, MIN(CASE WHEN result='correct' THEN ms END) AS first_ms
FROM _runs GROUP BY teamid, probid;
DROP TEMPORARY TABLE IF EXISTS _ac;
CREATE TEMPORARY TABLE _ac AS
SELECT f.teamid, f.probid, f.first_ms,
       CASE WHEN f.first_ms IS NULL THEN COUNT(r.submitid)
            ELSE 1 + SUM(CASE WHEN r.result<>'correct' AND r.ms<f.first_ms THEN 1 ELSE 0 END)
       END AS subs
FROM _first f JOIN _runs r ON r.teamid=f.teamid AND r.probid=f.probid
GROUP BY f.teamid, f.probid, f.first_ms;
UPDATE scorecache sc JOIN _ac a ON a.teamid=sc.teamid AND a.probid=sc.probid
SET sc.submissions_public=a.subs, sc.submissions_restricted=a.subs,
    sc.pending_public=0, sc.pending_restricted=0,
    sc.is_correct_public=IF(a.first_ms IS NULL,0,1), sc.is_correct_restricted=IF(a.first_ms IS NULL,0,1),
    sc.solvetime_public=IF(a.first_ms IS NULL,0,FLOOR(a.first_ms/1000)),
    sc.solvetime_restricted=IF(a.first_ms IS NULL,0,FLOOR(a.first_ms/1000))
WHERE sc.cid={cid};
-- Tries that are still on their way to qoj.ac are pending, not submissions:
-- counting them in both places printed "1 + 1 tries" for a single upload.
DROP TEMPORARY TABLE IF EXISTS _pend;
CREATE TEMPORARY TABLE _pend AS
SELECT s.teamid, s.probid, COUNT(*) AS waiting
FROM submission s JOIN judging j ON j.submitid=s.submitid
WHERE s.cid={cid} AND j.valid=1 AND (j.result IS NULL OR j.judge_completely=0)
GROUP BY s.teamid, s.probid;
UPDATE scorecache sc JOIN _pend p ON p.teamid=sc.teamid AND p.probid=sc.probid
SET sc.pending_public=p.waiting, sc.pending_restricted=p.waiting
WHERE sc.cid={cid};

DROP TEMPORARY TABLE IF EXISTS _rank;
CREATE TEMPORARY TABLE _rank AS
SELECT a.teamid, COUNT(a.first_ms) AS points,
       SUM(FLOOR(a.first_ms/60000) + FLOOR({penalty}/60)*(a.subs-1)) AS totaltime
FROM _ac a WHERE a.first_ms IS NOT NULL GROUP BY a.teamid;
UPDATE rankcache rc JOIN _rank r ON r.teamid=rc.teamid
SET rc.points_public=r.points, rc.points_restricted=r.points,
    rc.totaltime_public=r.totaltime, rc.totaltime_restricted=r.totaltime
WHERE rc.cid={cid};
