"""导入：读者的文件 → 片段（带"章.段"编号的文字）。

返回格式：
    {"title": 书名, "author": 作者（可能为空）, "chapters": [{"n": 1, "title": 章名, "paras": [段文字, ...]}, ...]}
片段编号 = "章号.段号"（都从 1 开始），例如 "3.12" 是第 3 章第 12 段。

支持（首批）：
  epub   标准库解析（zip + xml），按 spine 顺序取章，用书里的目录取章名
  txt    自动识别编码（UTF-8 / GB18030 / Big5 / UTF-16），按"第X章/回/篇/节"等分章，认不出就按字数切
  docx   标准库解析（zip + xml），按"标题"样式分章，没有就按文字规则
  pdf    文字版：用可选库 pypdf；没装或取不出字（扫描版）时给明确提示。首批不做扫描版 OCR

安全：文件有大小上限；epub/docx 是压缩包，解压后总大小也有上限（防压缩炸弹）；
      不用压缩包里的文件名拼本机路径；不执行文件里的任何内容。
"""
import os, re, io, zipfile, hashlib, html
from html.parser import HTMLParser
import xml.etree.ElementTree as ET

MAX_FILE = 200 * 1024 * 1024
MAX_UNZIP = 400 * 1024 * 1024
PARA_MAX = 1500          # 一段最长多少字，超过按句号切
CHUNK = 6000             # 没有章节标题时，每"章"大约多少字
MIN_CH = 80              # epub 里不到这么多字的页（封面、版权页、目录）整页丢弃
MIN_TITLE_ONLY = 15      # txt/docx 里正文不到这么多字的章，视为纯标题章，并到下一章


class ImportError_(Exception):
    """消息直接给读者看"""


def fingerprint(path):
    """文件内容的指纹，用来识别重复导入（同一个文件不重复处理、不重复花钱）"""
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


# ---------------- 通用：编码、分段、分章 ----------------
def _odd(text):
    """统计一段文字里"不像正常中文书"的字符：不是 ASCII、不是常用汉字区、不是中日韩标点和全角符号。
    用错了编码解出来的乱码，会夹很多假名、西里尔字母、生僻符号。"""
    n = 0
    for c in text:
        o = ord(c)
        if o < 0x80 or 0x4E00 <= o <= 0x9FFF or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF or 0x2010 <= o <= 0x206F:
            continue
        n += 1
    return n


def decode_text(raw):
    if raw.startswith(b'\xef\xbb\xbf'):
        return raw[3:].decode('utf-8', 'replace')
    if raw.startswith((b'\xff\xfe', b'\xfe\xff')):
        return raw.decode('utf-16', 'replace')
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        pass
    # gb18030（简体）和 big5（繁体）的字节范围重叠，哪个都可能"解得出来"但读成乱码。
    # 两个都解，选"奇怪字符"更少的；一样多时选 gb18030（简体书更常见）。
    best = None
    for enc in ('gb18030', 'big5'):
        try:
            t = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        score = _odd(t)
        if best is None or score < best[0]:
            best = (score, t)
    if best:
        return best[1]
    return raw.decode('utf-8', 'replace')


CH_PAT = re.compile(r'^\s*(?:'
    r'第\s*[零〇○一二三四五六七八九十百千两\d]+\s*[章回篇节卷部集折幕]'
    r'|[序跋]\s*$|序[言章幕]|楔子|引子|前言|后记|尾声|附录|自序|代序|跋|目录'
    r'|(?:chapter|book|part)\s+(?:[ivxlcdm]+|\d+)\b'
    r'|(?:prologue|epilogue|preface|introduction)\b'
    r')', re.I)


def is_heading(line):
    s = line.strip()
    if not s or len(s) > 40 or not CH_PAT.match(s):
        return False
    # 标题里不会有句号、问号、感叹号、分号、逗号；有的多半是正文里恰好以"第一章"开头的句子
    return not re.search(r'[。！？!?；;，,]', s)


def split_long(t):
    """太长的一段按句号切开"""
    if len(t) <= PARA_MAX:
        return [t]
    out, cur = [], ''
    for sent in re.split(r'(?<=[。！？!?」』”])', t):
        if len(cur) + len(sent) > PARA_MAX and cur:
            out.append(cur); cur = ''
        cur += sent
    if cur:
        out.append(cur)
    res = []
    for x in out:              # 一句就超长（没有句号）：在逗号处硬切
        while len(x) > PARA_MAX + 300:
            k = max(x.rfind(c, 0, PARA_MAX) for c in '，,；; ')
            k = k + 1 if k > PARA_MAX // 2 else PARA_MAX
            res.append(x[:k].strip()); x = x[k:].strip()
        if x:
            res.append(x)
    return res


def clean_paras(lines):
    """把一串行变成段：空行分段；去掉首尾空白；超长的切开"""
    paras, cur = [], []
    for ln in lines:
        s = ln.strip()
        if s:
            cur.append(s)
        elif cur:
            paras.append(''.join(cur) if _cjk(cur) else ' '.join(cur)); cur = []
    if cur:
        paras.append(''.join(cur) if _cjk(cur) else ' '.join(cur))
    out = []
    for p in paras:
        out += split_long(p)
    return out


def _cjk(lines):
    s = ''.join(lines)
    return sum('一' <= c <= '鿿' for c in s) > len(s) * 0.3


def chapters_from_text(text, default_title='正文'):
    """纯文字 → 章。按标题行分章；认不出标题时按字数切"""
    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    chs, cur_t, cur = [], None, []
    for ln in lines:
        if is_heading(ln):
            if cur_t is not None or any(x.strip() for x in cur):
                chs.append((cur_t or default_title, cur))
            cur_t, cur = ln.strip(), []
        else:
            cur.append(ln)
    chs.append((cur_t or default_title, cur))
    # 一章几乎没有正文（只有标题的"第一部"、"卷上"，或标题后紧跟另一个标题）：
    # 把它的标题并到下一章的标题前，只并一次、不连锁。有一定篇幅的短章（比如一两段的序言）照常保留。
    out, carry = [], ''
    for idx, (t, ls) in enumerate(chs):
        paras = clean_paras(ls)
        body = sum(len(p) for p in paras)
        if body < MIN_TITLE_ONLY and idx + 1 < len(chs) and not carry and t != default_title:
            carry = t          # 纯标题章：标题留给下一章
            if paras:
                out.append([t, paras]) if False else None
            continue
        if carry:
            t = carry + ' · ' + t
            carry = ''
        if paras:
            out.append([t, paras])
    if carry:                  # 最后一章也只有标题：没有可并的，丢弃
        pass
    # 没有认出任何标题：整本一"章"，按字数切
    if len(out) == 1 and out[0][0] == default_title:
        paras, out2, cur_p, n = out[0][1], [], [], 0
        for p in paras:
            cur_p.append(p); n += len(p)
            if n >= CHUNK:
                out2.append(['第 %d 部分' % (len(out2) + 1), cur_p]); cur_p, n = [], 0
        if cur_p:
            out2.append(['第 %d 部分' % (len(out2) + 1), cur_p])
        out = out2 or out
    return [{'n': i + 1, 'title': t, 'paras': p} for i, (t, p) in enumerate(out)]


def _book(title, author, chapters):
    chapters = [c for c in chapters if c['paras']]
    for i, c in enumerate(chapters):
        c['n'] = i + 1
    if not chapters:
        raise ImportError_('没有读到任何文字。文件可能是空的，或是扫描版（首批只支持文字版）。')
    return {'title': title, 'author': author, 'chapters': chapters}


def _name_from(path):
    return os.path.splitext(os.path.basename(path))[0]


# ---------------- txt ----------------
def load_txt(path):
    with open(path, 'rb') as f:
        text = decode_text(f.read())
    return _book(_name_from(path), '', chapters_from_text(text))


# ---------------- zip 安全 ----------------
def _open_zip(path):
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        raise ImportError_('这个文件已损坏，或不是有效的 epub / docx 文件。')
    total = sum(i.file_size for i in z.infolist())
    if total > MAX_UNZIP:
        raise ImportError_('这个文件解压后太大，已拒绝导入。')
    return z


# ---------------- epub ----------------
class _Text(HTMLParser):
    """把 xhtml 变成"块"：遇到 p/div/h1…/li/br 等就断开"""
    BLOCK = {'p', 'div', 'br', 'li', 'tr', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'section', 'blockquote'}
    SKIP = {'script', 'style', 'head'}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.cur, self.skip, self.heading = [], [], 0, None
        self.first_heading = None

    def handle_starttag(self, tag, a):
        if tag in self.SKIP:
            self.skip += 1
        if tag in self.BLOCK:
            self._flush()
        if tag in ('h1', 'h2', 'h3') and self.first_heading is None:
            self.heading = tag

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag in self.BLOCK:
            self._flush()
        if tag == self.heading:
            self.heading = None

    def handle_data(self, d):
        if not self.skip:
            self.cur.append(d)

    def _flush(self):
        s = re.sub(r'\s+', ' ', ''.join(self.cur)).strip()
        if s:
            if self.heading and self.first_heading is None:
                self.first_heading = s
            self.out.append(s)
        self.cur = []

    def close(self):
        super().close(); self._flush()


def _xhtml_blocks(raw):
    p = _Text()
    p.feed(decode_text(raw)); p.close()
    return p.out, p.first_heading


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def load_epub(path):
    z = _open_zip(path)
    try:
        container = ET.fromstring(z.read('META-INF/container.xml'))
        opf_path = next(e.attrib['full-path'] for e in container.iter() if _local(e.tag) == 'rootfile')
        opf = ET.fromstring(z.read(opf_path))
    except (KeyError, StopIteration, ET.ParseError):
        raise ImportError_('这个 epub 的结构读不出来，可能已损坏。')
    base = os.path.dirname(opf_path)
    manifest, spine, title, author = {}, [], '', ''
    for e in opf.iter():
        t = _local(e.tag)
        if t == 'item':
            manifest[e.attrib.get('id')] = (e.attrib.get('href', ''), e.attrib.get('media-type', ''))
        elif t == 'itemref':
            spine.append(e.attrib.get('idref'))
        elif t == 'title' and not title:
            title = (e.text or '').strip()
        elif t == 'creator' and not author:
            author = (e.text or '').strip()
    names = set(z.namelist())
    chs = []
    for idref in spine:
        href, mt = manifest.get(idref, ('', ''))
        if 'html' not in mt and not href.lower().endswith(('.xhtml', '.html', '.htm')):
            continue
        full = os.path.normpath(os.path.join(base, href.split('#')[0])).replace('\\', '/')
        if full not in names:
            continue
        blocks, head = _xhtml_blocks(z.read(full))
        if not blocks:
            continue
        paras = []
        for b in blocks:
            if head and b == head and not paras:
                continue                       # 章名不重复进正文
            paras += split_long(b)
        chs.append({'n': 0, 'title': head or ('第 %d 节' % (len(chs) + 1)), 'paras': paras})
    # 把只有几个字的页（封面、版权页、目录）去掉
    chs = [c for c in chs if sum(len(p) for p in c['paras']) >= MIN_CH or len(chs) == 1]
    return _book(title or _name_from(path), author, chs)


# ---------------- docx ----------------
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'


def load_docx(path):
    z = _open_zip(path)
    try:
        root = ET.fromstring(z.read('word/document.xml'))
    except (KeyError, ET.ParseError):
        raise ImportError_('这个 docx 的内容读不出来，可能已损坏。')
    paras = []
    for p in root.iter(W + 'p'):
        style = ''
        ppr = p.find(W + 'pPr')
        if ppr is not None:
            ps = ppr.find(W + 'pStyle')
            if ps is not None:
                style = ps.attrib.get(W + 'val', '')
        text = ''.join(t.text or '' for t in p.iter(W + 't')).strip()
        paras.append((style, text))
    chs, cur_t, cur = [], None, []
    has_style = any(s.lower().startswith(('heading', '标题')) and t for s, t in paras)
    for style, text in paras:
        head = (has_style and style.lower().startswith(('heading', '标题')) and text) or (not has_style and is_heading(text))
        if head and text:
            if cur:
                chs.append({'n': 0, 'title': cur_t or '正文', 'paras': sum([split_long(x) for x in cur], [])})
            cur_t, cur = text, []
        elif text:
            cur.append(text)
    if cur:
        chs.append({'n': 0, 'title': cur_t or '正文', 'paras': sum([split_long(x) for x in cur], [])})
    if len(chs) == 1 and chs[0]['title'] == '正文':
        chs = chapters_from_text('\n\n'.join(chs[0]['paras']))
    return _book(_name_from(path), '', chs)


# ---------------- pdf（文字版） ----------------
def load_pdf(path):
    try:
        import pypdf
    except ImportError:
        raise ImportError_('导入 PDF 需要先安装 pypdf：在终端运行 pip install pypdf（或改导入 epub、txt、docx）。')
    try:
        r = pypdf.PdfReader(path)
        pages = [(pg.extract_text() or '') for pg in r.pages]
    except Exception:
        raise ImportError_('这个 PDF 读不出来，可能已损坏或加了密码。')
    got = sum(len(p.strip()) for p in pages)
    if got < 50 * max(1, len(pages)) * 0.2:
        raise ImportError_('这是扫描版 PDF，首批只支持文字版 PDF。可以换成文字版，或先转成 epub、txt、docx。')
    # 去掉每页都重复出现的页眉页脚和页码
    lines_by_page = [[l.strip() for l in p.split('\n') if l.strip()] for p in pages]
    from collections import Counter
    cnt = Counter(l for ls in lines_by_page for l in set(ls))
    repeat = {l for l, c in cnt.items() if c >= max(3, len(pages) * 0.5) and len(l) < 40}
    text = '\n'.join('\n'.join(l for l in ls if l not in repeat and not re.fullmatch(r'[\d\-– ]+', l)) + '\n' for ls in lines_by_page)
    # PDF 的换行是版面换行，不是段落：把同一段断开的行接回去（空行才是分段）
    text = re.sub(r'(?<![。！？!?」』”\n])\n(?!\n)', '', text) if _cjk([text[:2000]]) else text
    return _book(_name_from(path), '', chapters_from_text(text))


LOADERS = {'.txt': load_txt, '.md': load_txt, '.epub': load_epub, '.docx': load_docx, '.pdf': load_pdf}
SUPPORTED = sorted(LOADERS)


def load(path):
    if not os.path.isfile(path):
        raise ImportError_('找不到这个文件：' + path)
    if os.path.getsize(path) > MAX_FILE:
        raise ImportError_('这个文件太大，已拒绝导入。')
    ext = os.path.splitext(path)[1].lower()
    fn = LOADERS.get(ext)
    if not fn:
        raise ImportError_('暂不支持 %s 格式。首批支持：%s。' % (ext or '无扩展名', '、'.join(SUPPORTED)))
    return fn(path)


def seg_id(ch, p):
    return '%d.%d' % (ch, p)


def parse_seg_id(s):
    a, b = s.split('.')
    return int(a), int(b)
