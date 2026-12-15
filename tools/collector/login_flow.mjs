// 登录交接：把需要登录的页面在一个专用空间里打开，然后交给用户操作。
// 由 collect.py 填入 LOGINS 后通过 `ego-browser nodejs` 执行。
const LOGINS = __LOGINS__; // [{id, name, url}]

const SPACE_NAME = LOGINS.length === 1 ? `Tokenbook 登录 · ${LOGINS[0].id}` : "Tokenbook 登录";

const spaces = await listTaskSpaces();
const entry = spaces.find((s) => s.name === SPACE_NAME);
let task;
if (!entry) {
  task = await taskSpace(SPACE_NAME);
} else if (entry.ownership === "user" || entry.ownership === "agentDelegatedToUser") {
  task = await takeOverTaskSpace(entry.id);
} else {
  task = await taskSpace(entry.id);
}

// task.page(label) 只引用已存在的页，而且永远返回真值——它不会建页。
// 以前这里直接 task.page(`p${i+1}`)，新空间只有 p1 时，p2…pN 全是空引用：
// goto 静默失败，日志却照样报「已打开 N 个」，用户只看到一个。
// 现在按 label 复用，没有就 newPage()，并且逐页验证落没落地。
const existing = new Map();
for (const p of await task.pages()) existing.set(p.label, p);

const hostOf = (u) => {
  try { return new URL(u).hostname.replace(/^www\./, ""); } catch (err) { return ""; }
};

const opened = [];
const failed = [];
for (let i = 0; i < LOGINS.length; i++) {
  const label = `p${i + 1}`;
  const page = existing.get(label) || (await task.newPage());
  let err1 = null;
  try {
    await page.goto(LOGINS[i].url, { waitUntil: "domcontentloaded" });
  } catch (err) {
    err1 = String((err && err.message) || err);
    try {
      await page.goto(LOGINS[i].url);   // 有些站点永远不触发 load，退回简单导航
      err1 = null;
    } catch (err2) {
      err1 = String((err2 && err2.message) || err2);
    }
  }
  const landed = err1 ? "" : await page.url().catch(() => "");
  // 只把「两次导航都失败」当失败。OAuth 跳转到别的域名是正常的，
  // 所以落地域名跟目标不同不算错，只如实回报。
  if (err1 || !hostOf(landed) || !landed.startsWith("https://")) {
    failed.push({ id: LOGINS[i].id, label, error: "未能打开官网" });
    continue;
  }
  opened.push({ id: LOGINS[i].id, label, host: hostOf(landed) });
}

await task.handOff();
console.log(JSON.stringify({
  taskSpaceId: task.spaceId,
  asked: LOGINS.length,
  opened: opened.map((o) => o.id),
  pages: opened,
  failed,
}));
