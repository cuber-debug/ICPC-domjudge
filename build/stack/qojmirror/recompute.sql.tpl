SET @s := (SELECT starttime FROM contest WHERE cid={cid});
-- 补齐缺失的缓存行（队伍/题目都是新导入时不会有）
INSERT IGNORE INTO scorecache (cid,teamid,probid,submissions_restricted,pending_restricted,solvetime_restricted,is_correct_restricted,submissions_public,pending_public,solvetime_public,is_correct_public,is_first_to_solve)
SELECT {cid}, t.teamid, cp.probid, 0,0,0,0,0,0,0,0,0 FROM team t JOIN contestproblem cp ON cp.cid={cid};
INSERT IGNORE INTO rankcache (cid,teamid,points_restricted,totaltime_restricted,points_public,totaltime_public)
SELECT {cid}, t.teamid, 0,0,0,0 FROM team t;
-- 先清零，避免已删除的提交残留分数
UPDATE scorecache SET submissions_public=0, submissions_restricted=0, pending_public=0, pending_restricted=0,
       is_correct_public=0, is_correct_restricted=0, solvetime_public=0, solvetime_restricted=0 WHERE cid={cid};
UPDATE rankcache SET points_public=0, points_restricted=0, totaltime_public=0, totaltime_restricted=0 WHERE cid={cid};
DROP TEMPORARY TABLE IF EXISTS _ac;
CREATE TEMPORARY TABLE _ac AS
SELECT s.teamid, s.probid,
       MIN(CASE WHEN j.result='correct' THEN
             IF(s.externalid LIKE 'xcp:%',
                CAST(SUBSTRING_INDEX(s.externalid,':',-1) AS UNSIGNED),
                ROUND((s.submittime - @s) * 1000))
           END) AS first_ms,
       COUNT(DISTINCT s.submitid) AS subs
FROM submission s JOIN judging j ON j.submitid=s.submitid
WHERE s.cid={cid} AND j.valid=1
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
