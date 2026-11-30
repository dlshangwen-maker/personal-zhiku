"""导入器测试。样本文件全部在测试里用程序生成，不依赖任何外部文件。"""
import os, sys, zipfile, tempfile, shutil, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'server'))
import importer

SAMPLE = ('序言\n\n这是序言的内容，介绍这本书的由来。\n\n'
          '第一章 缘起\n\n他在一个雨天做出了决定。可以撤回的决定，宜快不宜慢。\n\n损失只要在可承受的范围内，就值得试。\n\n'
          '第二章 取舍\n\n得到一样东西，就必须放弃另一样。\n\n先写下这件事究竟要达成什么。\n')


def make_epub(path, chapters, title='示例书', author='示例作者'):
    ns = 'http://www.idpf.org/2007/opf'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('mimetype', 'application/epub+zip')
        z.writestr('META-INF/container.xml',
                   '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0">'
                   '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        items = ''.join('<item id="c%d" href="c%d.xhtml" media-type="application/xhtml+xml"/>' % (i, i) for i in range(len(chapters)))
        refs = ''.join('<itemref idref="c%d"/>' % i for i in range(len(chapters)))
        z.writestr('OEBPS/content.opf',
                   '<?xml version="1.0"?><package xmlns="%s" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                   '<dc:title>%s</dc:title><dc:creator>%s</dc:creator></metadata><manifest>%s</manifest><spine>%s</spine></package>' % (ns, title, author, items, refs))
        for i, (head, paras) in enumerate(chapters):
            body = '<h1>%s</h1>' % head + ''.join('<p>%s</p>' % p for p in paras)
            z.writestr('OEBPS/c%d.xhtml' % i, '<html><head><title>x</title></head><body>%s</body></html>' % body)


def make_docx(path, items):
    W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    ps = ''
    for style, text in items:
        sty = '<w:pPr><w:pStyle w:val="%s"/></w:pPr>' % style if style else ''
        ps += '<w:p>%s<w:r><w:t>%s</w:t></w:r></w:p>' % (sty, text)
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        z.writestr('word/document.xml', '<?xml version="1.0"?><w:document xmlns:w="%s"><w:body>%s</w:body></w:document>' % (W, ps))


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def p(self, name):
        return os.path.join(self.d, name)


class TestTxt(Base):
    def test_chapters_and_numbering(self):
        with open(self.p('书.txt'), 'w', encoding='utf-8') as f:
            f.write(SAMPLE)
        b = importer.load(self.p('书.txt'))
        self.assertEqual(b['title'], '书')
        titles = [c['title'] for c in b['chapters']]
        self.assertIn('第一章 缘起', titles)
        self.assertIn('第二章 取舍', titles)
        ch1 = next(c for c in b['chapters'] if c['title'] == '第一章 缘起')
        self.assertEqual(len(ch1['paras']), 2)
        self.assertEqual([c['n'] for c in b['chapters']], list(range(1, len(b['chapters']) + 1)))

    def test_short_preface_kept_and_title_only_chapter_merged_once(self):
        text = ('序言\n\n这是一段不算太短的序言内容，介绍这本书的由来和写作缘起。\n\n'
                '第一部\n\n第一章 缘起\n\n' + '正文甲。' * 20 + '\n\n第二章 取舍\n\n' + '正文乙。' * 20 + '\n')
        with open(self.p('m.txt'), 'w', encoding='utf-8') as f:
            f.write(text)
        b = importer.load(self.p('m.txt'))
        titles = [c['title'] for c in b['chapters']]
        self.assertEqual(titles[0], '序言')
        self.assertIn('第一部 · 第一章 缘起', titles)
        self.assertIn('第二章 取舍', titles)
        self.assertEqual(len(titles), 3)

    def test_gb18030_and_big5_and_utf16(self):
        simp = '第一章 缘起\n\n可以撤回的决定，宜快不宜慢。损失可承受，就值得试。\n'
        trad = '第一章 緣起\n\n可以撤回的決定，宜快不宜慢。損失可承受，就值得試。\n'
        for enc, text, key in (('gb18030', simp, '可以撤回的决定'), ('big5', trad, '可以撤回的決定'), ('utf-16', simp, '可以撤回的决定')):
            with open(self.p('a.txt'), 'wb') as f:
                f.write(text.encode(enc))
            b = importer.load(self.p('a.txt'))
            self.assertTrue(any(key in p for c in b['chapters'] for p in c['paras']), enc)


    def test_encoding_detection_on_longer_text(self):
        simp = ('第一章 缘起\n\n' + '可以撤回的决定，宜快不宜慢。损失只要在可承受的范围内，就值得试。' * 5 + '\n')
        trad = ('第一章 緣起\n\n' + '可以撤回的決定，宜快不宜慢。損失只要在可承受的範圍內，就值得試。' * 5 + '\n')
        for enc, text in (('gb18030', simp), ('big5', trad)):
            self.assertEqual(importer.decode_text(text.encode(enc)), text, enc)

    def test_no_headings_splits_by_size(self):
        text = '\n\n'.join('这是第 %d 段内容，写了一些没有标题可分的文字。' % i * 6 for i in range(200))
        with open(self.p('b.txt'), 'w', encoding='utf-8') as f:
            f.write(text)
        b = importer.load(self.p('b.txt'))
        self.assertGreater(len(b['chapters']), 1)
        self.assertTrue(all(c['title'].startswith('第 ') for c in b['chapters']))

    def test_long_paragraph_is_split(self):
        text = '第一章\n\n' + '很长的一句话没有标点' * 400 + '。' + '后面还有一句。'
        with open(self.p('c.txt'), 'w', encoding='utf-8') as f:
            f.write(text)
        b = importer.load(self.p('c.txt'))
        self.assertTrue(all(len(p) <= importer.PARA_MAX + 300 for c in b['chapters'] for p in c['paras']))

    def test_sentence_starting_with_chapter_is_not_a_heading(self):
        self.assertFalse(importer.is_heading('第一章里他做了一个决定，后来又改了主意。'))
        self.assertTrue(importer.is_heading('第一章 缘起'))
        self.assertTrue(importer.is_heading('第十二回'))
        self.assertTrue(importer.is_heading('Chapter 3'))

    def test_empty_file_gives_clear_message(self):
        open(self.p('e.txt'), 'w').close()
        with self.assertRaises(importer.ImportError_) as cm:
            importer.load(self.p('e.txt'))
        self.assertIn('没有读到任何文字', str(cm.exception))


class TestEpub(Base):
    def test_basic(self):
        make_epub(self.p('x.epub'), [('第一章 缘起', ['可以撤回的决定，宜快不宜慢。' * 8, '损失可承受，就值得试。' * 8]),
                                     ('第二章 取舍', ['得到一样，必须放弃另一样。' * 10])])
        b = importer.load(self.p('x.epub'))
        self.assertEqual((b['title'], b['author']), ('示例书', '示例作者'))
        self.assertEqual([c['title'] for c in b['chapters']], ['第一章 缘起', '第二章 取舍'])
        self.assertEqual(len(b['chapters'][0]['paras']), 2)
        self.assertNotIn('第一章 缘起', b['chapters'][0]['paras'][0], '章名不重复进正文')

    def test_tiny_pages_dropped(self):
        make_epub(self.p('y.epub'), [('封面', ['封']), ('第一章', ['正文内容很长。' * 20])])
        b = importer.load(self.p('y.epub'))
        self.assertEqual(len(b['chapters']), 1)

    def test_corrupt_epub(self):
        with open(self.p('z.epub'), 'wb') as f:
            f.write(b'not a zip')
        with self.assertRaises(importer.ImportError_) as cm:
            importer.load(self.p('z.epub'))
        self.assertIn('损坏', str(cm.exception))

    def test_zip_bomb_rejected(self):
        old = importer.MAX_UNZIP
        importer.MAX_UNZIP = 1000
        try:
            make_epub(self.p('big.epub'), [('章', ['很长的正文。' * 500])])
            with self.assertRaises(importer.ImportError_) as cm:
                importer.load(self.p('big.epub'))
            self.assertIn('太大', str(cm.exception))
        finally:
            importer.MAX_UNZIP = old

    def test_path_traversal_in_manifest_not_read(self):
        with zipfile.ZipFile(self.p('t.epub'), 'w') as z:
            z.writestr('META-INF/container.xml', '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf"/></rootfiles></container>')
            z.writestr('OEBPS/content.opf', '<package xmlns="http://www.idpf.org/2007/opf"><manifest><item id="a" href="../../../etc/passwd" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="a"/></spine></package>')
        with self.assertRaises(importer.ImportError_):
            importer.load(self.p('t.epub'))


class TestDocx(Base):
    def test_heading_styles(self):
        make_docx(self.p('a.docx'), [('Heading1', '第一章 缘起'), ('', '可以撤回的决定，宜快不宜慢。'), ('', '损失可承受，就值得试。'),
                                     ('Heading1', '第二章 取舍'), ('', '得到一样，必须放弃另一样。')])
        b = importer.load(self.p('a.docx'))
        self.assertEqual([c['title'] for c in b['chapters']], ['第一章 缘起', '第二章 取舍'])
        self.assertEqual(len(b['chapters'][0]['paras']), 2)

    def test_no_styles_falls_back_to_text_rules(self):
        make_docx(self.p('b.docx'), [('', '第一章 缘起'), ('', '内容甲。' * 30), ('', '第二章 取舍'), ('', '内容乙。' * 30)])
        b = importer.load(self.p('b.docx'))
        self.assertEqual(len(b['chapters']), 2)

    def test_corrupt_docx(self):
        with open(self.p('c.docx'), 'wb') as f:
            f.write(b'xxx')
        with self.assertRaises(importer.ImportError_):
            importer.load(self.p('c.docx'))


class TestPdf(Base):
    def test_not_a_pdf_gives_message(self):
        with open(self.p('a.pdf'), 'wb') as f:
            f.write(b'%PDF-1.4 broken')
        with self.assertRaises(importer.ImportError_):
            importer.load(self.p('a.pdf'))


class TestCommon(Base):
    def test_unsupported_and_missing(self):
        with open(self.p('a.xyz'), 'w') as f:
            f.write('x')
        with self.assertRaises(importer.ImportError_) as cm:
            importer.load(self.p('a.xyz'))
        self.assertIn('暂不支持', str(cm.exception))
        with self.assertRaises(importer.ImportError_):
            importer.load(self.p('nope.txt'))

    def test_fingerprint_same_for_same_content(self):
        for n in ('a.txt', 'b.txt'):
            with open(self.p(n), 'w', encoding='utf-8') as f:
                f.write(SAMPLE)
        with open(self.p('c.txt'), 'w', encoding='utf-8') as f:
            f.write(SAMPLE + '。')
        self.assertEqual(importer.fingerprint(self.p('a.txt')), importer.fingerprint(self.p('b.txt')))
        self.assertNotEqual(importer.fingerprint(self.p('a.txt')), importer.fingerprint(self.p('c.txt')))

    def test_seg_id_roundtrip(self):
        self.assertEqual(importer.seg_id(3, 12), '3.12')
        self.assertEqual(importer.parse_seg_id('3.12'), (3, 12))

    def test_chinese_and_space_in_filename(self):
        p = self.p('周恩来 年谱（上）.txt')
        with open(p, 'w', encoding='utf-8') as f:
            f.write(SAMPLE)
        self.assertEqual(importer.load(p)['title'], '周恩来 年谱（上）')


if __name__ == '__main__':
    unittest.main()
