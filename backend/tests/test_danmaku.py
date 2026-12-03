from __future__ import annotations

import zlib

from app.bili.danmaku import _decompress, parse_danmaku_xml


def test_parse_danmaku_xml():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<i><chatserver>chat.bilibili.com</chatserver>
<d p="12.34,1,25,16777215,1700000000,0,abc,1">滚动弹幕</d>
<d p="15.00,5,25,16711680,1700000000,0,def,1">顶部弹幕</d>
<d p="16.00,4,18,255,1700000000,0,ghi,1">底部弹幕</d>
<d p="17.00,8,25,0,1700000000,0,jkl,1">未知模式</d>
<d p="18.00,1,25,16777215">缺少字段</d>
<d p="19.00,1,25,16777215,1,0,mno,1">   </d>
<d p="20.00,1,25,16777215,1,0,pqr,1">特殊 &amp; 字符</d>
</i>"""
    items = parse_danmaku_xml(xml)
    assert len(items) == 4
    assert items[0] == {"t": 12.34, "mode": 1, "size": 25, "color": 16777215, "text": "滚动弹幕"}
    assert items[1]["mode"] == 5
    assert items[2]["mode"] == 4
    assert items[3]["text"] == "特殊 & 字符"


def test_parse_danmaku_malformed():
    text = '<i><d p="1.0,1,25,16777215,0,0,x,1">坏掉的 & 文本</d></i>'
    items = parse_danmaku_xml(text)
    assert len(items) == 1
    assert items[0]["text"] == "坏掉的 & 文本"


def test_decompress():
    payload = b'<i><d p="1,1,25,0,0,0,x,1">hi</d></i>'
    compressed = zlib.compress(payload)
    assert _decompress(compressed) == payload
    assert _decompress(payload) == payload
