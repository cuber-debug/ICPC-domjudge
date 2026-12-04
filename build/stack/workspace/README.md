# 比赛工作区（icpc/）

这里放你这场比赛的全部东西：代码、题面 PDF、样例数据、草稿。

```
~/icpc/
├─ README.md          本文件
├─ c<比赛号>/          每场虚拟赛一个目录，导入比赛时自动建立
│  ├─ src/            你的代码，建议 A.cpp / B.cpp 这样按题号命名
│  ├─ statements/     题面 PDF（VS Code 里点开就能看）
│  └─ contest.json    这场比赛的 QOJ 编号、题号与题名对照
```

## 怎么提交（三种方式，任选）

提交之前先 **cd 到这场比赛目录**，命令里的相对路径才是相对这个目录：

```bash
cd ~/icpc/c2641          # 换成你自己的比赛号，ls ~/icpc 可以看到
```

1. **终端提交（最快）**

   ```bash
   submit --problem A src/A.cpp          # 语言按扩展名识别：cpp/c/java/py
   submit --problem B --language py3 src/B.py
   ```

   它会打印提交编号，然后等判题结果（AC / WA / TLE / RE…）；加 `--no-wait` 只提交不等结果。

2. **网页粘贴提交**

   浏览器打开 `http://127.0.0.1/team/submit`，点「粘贴代码」，把代码贴进文本框，会自动识别语言；选好题目点 Submit。

3. **网页上传文件**

   同一页面的「上传文件」，选 `src/A.cpp` 上传。

提交哪个题就用哪一题的字母（A、B、C…），题号与题名的对照写在 `contest.json` 里，也可以直接看题目列表页 `http://127.0.0.1/team/problems`。

## 题面与扩展

- 题面 PDF 在 `statements/`，VS Code 里直接双击打开（已装 `vscode-pdf`）。
- 已预装扩展：C/C++（`ms-vscode.cpptools`）、Code Runner（右上角三角直接跑）、CPH（本地对拍/样例）。
- 想看板：`http://127.0.0.1/team/scoreboard`；想改比赛设置：`http://127.0.0.1:8091/settings`。
