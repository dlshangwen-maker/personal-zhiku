"""数据库：SQLite，一个文件（数据文件夹里的 zhiku.db），不用装数据库软件。

每次操作开一个连接、用完就关：简单，也避开多线程共用连接的麻烦。写入用事务，一批写入要么全成功要么全不写。
时间统一存秒级时间戳（浮点），显示时再转。所有可由读者删除的东西，用 deleted 标志做"软删除"，数据保留可恢复。
"""
import sqlite3, json, time
import config

SCHEMA = '''
-- 模型调用记账（阶段一已有）
create table if not exists model_calls(
  id integer primary key autoincrement,
  t real, day text, task text, obj text default '', provider text, model text,
  ok integer, ms integer,
  tokens_in integer default 0, tokens_out integer default 0, tokens_cached integer default 0,
  usage_known integer default 0,      -- 接口有没有返回用量；没有时三个 token 列是 0，不代表真的没用
  err text default '');
create index if not exists calls_day on model_calls(day);

-- 来源：一份导入的资料
create table if not exists sources(
  id integer primary key autoincrement,
  title text, author text default '', kind text default '书',   -- 书 / 播客 / 网页
  fmt text default '', fingerprint text default '', url text default '',
  status text default 'queued',     -- queued / waiting_model / processing / done / failed
  step text default '', progress integer default 0, err text default '',
  err_permanent integer default 0,  -- 1：重试没有用（例如扫描版 PDF）
  imported real, deleted integer default 0, deleted_t real default 0);
create unique index if not exists sources_fp on sources(fingerprint) where fingerprint != '';

-- 片段：带编号的文字。seg 形如 "3.12"（第 3 章第 12 段）；播客用同样形式，章是时间段
create table if not exists segments(
  id integer primary key autoincrement,
  source integer not null, ch integer not null, p integer not null,
  ch_title text default '', text text not null);
create index if not exists seg_src on segments(source, ch, p);

-- 痕迹：读者的划线和想法（读者的资产，不进图谱，不影响专家）
create table if not exists marks(
  id integer primary key autoincrement,
  source integer not null, ch integer not null, p integer not null,
  kind text not null,               -- 划线 / 想法
  quote text not null, note text default '', t real);

-- 图谱：节点和关系
create table if not exists nodes(
  id integer primary key autoincrement,
  kind text not null,               -- 观点 / 概念 / 方法 / 案例 / 原话
  text text not null, author text default '',
  source integer not null, ch integer not null, p integer not null,   -- 出处（片段编号）
  basis text default '原文明说',      -- 原文明说 / 据此推断
  topic text default '',
  merged_into integer default 0,    -- 被合并到哪个节点；0 表示它自己是主节点
  created real);
create index if not exists nodes_src on nodes(source);
create index if not exists nodes_topic on nodes(topic);

create table if not exists edges(
  id integer primary key autoincrement,
  a integer not null, b integer not null,
  rel text not null,                -- 支持 / 反对 / 依赖 / 说明 / 演变 / 同指
  basis text default '原文明说',
  why text default '', why_basis text default '');   -- 演变的原因及其依据类型

-- 专家
create table if not exists experts(
  id integer primary key autoincrement,
  name text not null, kind text not null,            -- 岗位 / 领域 / 思维
  tagline text default '',
  status text default 'suggested',   -- suggested（可生成）/ generating / ready / evolvable / evolving / deleted
  prev_status text default '',
  topics text default '[]',          -- 这位专家覆盖的图谱主题（JSON 列表）
  profile text default '{}',         -- 画像、知识边界（JSON）
  dims text default '[]',            -- 能力维度（JSON）：[{name, quote_count, author_count, level}]
  author_count integer default 0, node_count integer default 0,
  progress integer default 0,
  created real, updated real);

create table if not exists expert_log(
  id integer primary key autoincrement, expert integer not null, t real, text text);

-- 对话
create table if not exists threads(
  id integer primary key autoincrement,
  title text default '新对话', experts text default '[]', model text default '',
  created real, updated real, deleted integer default 0);
create table if not exists messages(
  id integer primary key autoincrement,
  thread integer not null, role text not null,       -- me / ex
  expert integer default 0, text text default '',
  parts text default '[]',           -- 回答的结构化片段（含标注）JSON
  status text default 'done',        -- done / error / stopped / pending
  err text default '', attachments text default '[]', t real);

-- 后台任务
create table if not exists jobs(
  id integer primary key autoincrement,
  kind text not null,                -- source / expert / evolve / output / download
  ref integer default 0, step text default '', progress integer default 0,
  status text default 'queued',      -- queued / running / done / failed / cancelled
  err text default '', tries integer default 0, created real, updated real);

-- 资料生产的产物
create table if not exists outputs(
  id integer primary key autoincrement,
  kind text not null,                -- skill / cards / web / ebook
  title text not null, sources text default '[]',
  status text default 'queued', progress integer default 0, err text default '',
  body text default '', created real);
'''

# 老库升级：给已存在的表补列，不丢数据
MIGRATIONS = [
    ("model_calls", "obj", "alter table model_calls add column obj text default ''"),
]


def _conn():
    c = sqlite3.connect(config.path('zhiku.db'), timeout=30)
    c.executescript(SCHEMA)
    for table, col, ddl in MIGRATIONS:
        cols = {r[1] for r in c.execute('pragma table_info(%s)' % table)}
        if col not in cols:
            c.execute(ddl)
    c.commit()
    return c


def run(sql, args=()):
    c = _conn()
    try:
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid
    finally:
        c.close()


def rows(sql, args=()):
    c = _conn()
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def one(sql, args=()):
    r = rows(sql, args)
    return r[0] if r else None


def tx(fn):
    """在一个事务里做一批写入：fn(conn)；出错就全部回滚"""
    c = _conn()
    try:
        r = fn(c)
        c.commit()
        return r
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()


def now():
    return time.time()


def jdump(x):
    return json.dumps(x, ensure_ascii=False)


def jload(s, default=None):
    try:
        return json.loads(s) if s else default
    except (TypeError, ValueError):
        return default
