DROP TEMPORARY TABLE IF EXISTS _ac;
CREATE TEMPORARY TABLE _ac AS
SELECT s.teamid, s.probid,
       MIN(CASE WHEN j.result='correct' THEN CAST(SUBSTRING_INDEX(s.externalid,':',-1) AS UNSIGNED) END) AS first_ms,
       COUNT(DISTINCT s.submitid) AS subs
FROM submission s JOIN judging j ON j.submitid=s.submitid
WHERE s.cid={cid} AND s.externalid LIKE 'xcp:%' AND j.valid=1
GROUP BY s.teamid, s.probid;
UPDATE scorecache sc JOIN _ac a ON a.teamid=sc.teamid AND a.probid=sc.probid
SET sc.submissions_public=a.subs, sc.submissions_restricted=a.subs,
    sc.pending_public=0, sc.pending_restricted=0,
    sc.is_correct_public=IF(a.first_ms IS NULL,0,1), sc.is_correct_restricted=IF(a.first_ms IS NULL,0,1),
    sc.solvetime_public=IF(a.first_ms IS NULL,0,FLOOR(a.first_ms/1000)),
    sc.solvetime_restricted=IF(a.first_ms IS NULL,0,FLOOR(a.first_ms/1000))
WHERE sc.cid={cid};
DROP TEMPORARY TABLE IF EXISTS _rank;
CREATE TEMPORARY TABLE _rank AS
SELECT a.teamid, COUNT(a.first_ms) AS points,
       SUM(FLOOR(a.first_ms/60000) + 20*(a.subs-1)) AS totaltime
FROM _ac a WHERE a.first_ms IS NOT NULL GROUP BY a.teamid;
UPDATE rankcache rc JOIN _rank r ON r.teamid=rc.teamid
SET rc.points_public=r.points, rc.points_restricted=r.points,
    rc.totaltime_public=r.totaltime, rc.totaltime_restricted=r.totaltime
WHERE rc.cid={cid};
