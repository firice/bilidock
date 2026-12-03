from app.bili.comments import parse_comment
from app.media_token import decode


def test_comment_image_fields_are_normalized_and_proxied():
    item = {
        "rpid": 1,
        "content": {
            "message": "文字回复",
            "picture": [{"img_src": "https://i0.hdslb.com/bfs/a.jpg", "img_width": 640, "img_height": 480}],
            "rich_text_nodes": [
                {"type": "image", "attrs": {"url": "https://i0.hdslb.com/bfs/b.jpg", "width": 320, "height": 240}}
            ],
        },
    }
    result = parse_comment(item)
    assert result["content"] == "文字回复"
    assert len(result["pictures"]) == 2
    assert all(pic["url"].startswith("/img?u=") for pic in result["pictures"])
    assert decode(result["pictures"][0]["url"].split("u=", 1)[1]) == "https://i0.hdslb.com/bfs/a.jpg"
    assert result["pictures"][0]["width"] == 640
    assert result["pictures"][1]["height"] == 240


def test_string_picture_field_is_supported():
    result = parse_comment({"rpid": 2, "content": {"message": "ok", "picture": '[{"url":"//i0.hdslb.com/bfs/c.jpg"}]'}})
    assert result["content"] == "ok"
    assert len(result["pictures"]) == 1
    assert decode(result["pictures"][0]["url"].split("u=", 1)[1]) == "https://i0.hdslb.com/bfs/c.jpg"
