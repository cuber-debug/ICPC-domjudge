#!/usr/bin/env bash
# 显示当前比赛的：比赛名 / 部分队伍名 / 题目名
#
# 用法（在客机里跑，accuber 账号即可）：
#   bash tools/show_round.sh            # 当前启用的那场
#   bash tools/show_round.sh 25         # 指定 DOMjudge cid
#   bash tools/show_round.sh 25 -n 10   # 每类各列 10 支队伍
#
# 数据来自客机本地：DOMjudge 数据库（contest / contestproblem / team）
# 以及 /etc/qojmirror/config.json（榜源与 QOJ 编号）。
set -u
CID=""; SAMPLE=5
while [ $# -gt 0 ]; do
  case "$1" in
    -n) SAMPLE="$2"; shift 2 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) CID="$1"; shift ;;
  esac
done

# 客机给 accuber 留了 qojjudge 的 .my.cnf（600，只读用），直接连库；
# 没有它就退回 sudoers 里的 `mysql domjudge`（那条规则只接受不带参数的 mysql）。
q() {
  if [ -r /opt/qojjudge/.my.cnf ]; then
    mysql --defaults-extra-file=/opt/qojjudge/.my.cnf domjudge -N -B -e "$1"
  elif [ -r /etc/qojbridge.env ]; then
    MYSQL_PWD=$(sed -n 's/^DJ_DB_PASS=//p' /etc/qojbridge.env) \
      mysql -u domjudge domjudge -N -B -e "$1"
  else
    printf '%s\n' "$1" | sudo -n mysql domjudge 2>/dev/null | tail -n +2
  fi
}

[ -n "$CID" ] || CID=$(q "SELECT cid FROM contest WHERE enabled=1 ORDER BY cid DESC LIMIT 1;")
[ -n "$CID" ] || { echo "没有启用的比赛（先在控制台里选一场）"; exit 1; }

row=$(q "SELECT cid, shortname, name,
                FLOOR(UNIX_TIMESTAMP(FROM_UNIXTIME(starttime))),
                FLOOR(UNIX_TIMESTAMP(FROM_UNIXTIME(endtime))),
                FLOOR(UNIX_TIMESTAMP(FROM_UNIXTIME(freezetime)))
         FROM contest WHERE cid=$CID;")
[ -n "$row" ] || { echo "找不到 cid=$CID 的比赛"; exit 1; }
C_CID=$(echo "$row" | cut -f1); C_SHORT=$(echo "$row" | cut -f2)
C_NAME=$(echo "$row" | cut -f3); C_START=$(echo "$row" | cut -f4)
C_END=$(echo "$row" | cut -f5); C_FREEZE=$(echo "$row" | cut -f6)
fmt() { date -d "@$1" '+%Y-%m-%d %H:%M' 2>/dev/null; }
now=$(date +%s)

echo "== 比赛"
echo "  DOMjudge cid $C_CID  ($C_SHORT)"
echo "  名称  $C_NAME"
echo "  时间  $(fmt "$C_START") → $(fmt "$C_END")  封榜 $(fmt "$C_FREEZE")"
if [ "$now" -lt "$C_START" ]; then
  echo "  状态  未开始（还有 $(( (C_START-now)/60 )) 分钟）"
elif [ "$now" -gt "$C_END" ]; then
  echo "  状态  已结束"
else
  echo "  状态  进行中（第 $(( (now-C_START)/60 )) 分钟 / 共 $(( (C_END-C_START)/60 )) 分钟）"
fi

# 榜源 / QOJ 编号（客机上控制台写的那份配置）
CFG=/etc/qojmirror/config.json
if [ -r "$CFG" ] && command -v python3 >/dev/null 2>&1; then
  python3 - "$CFG" <<'PY'
import json, sys
try:
    c = json.load(open(sys.argv[1]))
except Exception:
    sys.exit(0)
bits = []
if c.get("qoj_cid"):
    bits.append("QOJ %s" % c["qoj_cid"])
if c.get("source_path"):
    bits.append("榜源 %s" % c["source_path"])
if c.get("official_url"):
    bits.append(c["official_url"])
if bits:
    print("  配置  " + "  ".join(bits))
PY
fi

echo
echo "== 题目"
q "SELECT cp.shortname, p.name, p.timelimit, p.memlimit
   FROM contestproblem cp JOIN problem p USING(probid)
   WHERE cp.cid=$C_CID ORDER BY cp.shortname;" |
while IFS=$'\t' read -r letter name tl ml; do
  mem=$(( ml / 1024 ))
  printf '  %-2s  %-34s  %ss / %sMB\n' "$letter" "$name" "$tl" "$mem"
done
echo "  共 $(q "SELECT COUNT(*) FROM contestproblem WHERE cid=$C_CID;") 题"

echo
total=$(q "SELECT COUNT(*) FROM contestteam WHERE cid=$C_CID;")
official=$(q "SELECT COUNT(*) FROM contestteam ct JOIN team t ON t.teamid=ct.teamid
              WHERE ct.cid=$C_CID AND t.categoryid=3;")
starred=$(q "SELECT COUNT(*) FROM contestteam ct JOIN team t ON t.teamid=ct.teamid
             WHERE ct.cid=$C_CID AND t.categoryid=4;")
echo "== 队伍（共 $total：正式 $official / 打星 $starred）"
echo "  -- 正式"
q "SELECT t.name FROM contestteam ct JOIN team t ON t.teamid=ct.teamid
   WHERE ct.cid=$C_CID AND t.categoryid=3 ORDER BY t.name LIMIT $SAMPLE;" |
  sed 's/^/     /'
if [ "$starred" -gt 0 ]; then
  echo "  -- 打星"
  q "SELECT t.name FROM contestteam ct JOIN team t ON t.teamid=ct.teamid
     WHERE ct.cid=$C_CID AND t.categoryid=4 ORDER BY t.name LIMIT $SAMPLE;" |
    sed 's/^/     /'
fi
