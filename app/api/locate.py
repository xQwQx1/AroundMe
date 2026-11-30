"""浏览器定位页。

为什么需要单独一个页面：
Streamlit 的 `components.html` 跑在 iframe 里，iframe 的 sandbox 不允许改父页面
地址（没有 allow-top-navigation）。在 iframe 里点“使用我的位置”，坐标只能显示在
iframe 内的小字里，页面本身不会变——用户看到的“没反应”就是这么来的。

所以改成：侧边栏放一个普通链接，浏览器整页跳到 `/locate`（一个普通网页，不在
iframe 里），拿到坐标后 `location.replace` 回 Streamlit，并带上 `?lat=&lng=&acc=`。
Streamlit 侧只接收一次参数，随后把参数从地址栏清掉。
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

DEFAULT_RETURN = "http://127.0.0.1:8501/"


def safe_return_url(candidate: str | None, default: str = DEFAULT_RETURN) -> str:
    """把用户传来的回跳地址收敛成安全的 http(s) URL。"""
    for raw in (candidate, default):
        if not raw:
            continue
        text = raw.strip()
        parts = urlsplit(text)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            continue
        return text
    return DEFAULT_RETURN


def build_locate_page(return_url: str) -> str:
    """返回定位页 HTML。坐标拿到后整页跳回 return_url。"""
    # 回跳地址来自查询参数，必须转义成不能在 <script> 里截断的字符串，
    # 否则 ?return=</script>... 就能在这张页面上注入脚本。
    target = (
        json.dumps(return_url, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return _PAGE.replace("__RETURN_URL__", target)


_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>AroundMe · 正在定位</title>
<style>
  :root { color-scheme: light; }
  body {
    margin: 0; min-height: 100vh; display: flex; align-items: center;
    justify-content: center; background: #f6f7f9; color: #111827;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC",
                 "Microsoft YaHei", sans-serif;
  }
  .card {
    width: min(520px, 92vw); padding: 28px 30px; background: #fff;
    border: 1px solid #e5e7eb; border-radius: 16px;
    box-shadow: 0 1px 3px rgba(17, 24, 39, .06);
  }
  h1 { font-size: 20px; margin: 0 0 8px; }
  p { margin: 0 0 10px; color: #4b5563; font-size: 14px; line-height: 1.6; }
  .status { font-size: 14px; font-weight: 600; color: #1f6feb; margin: 14px 0 8px; }
  .status.err { color: #b91c1c; }
  code { background: #f3f4f6; padding: 2px 6px; border-radius: 6px; font-size: 13px; }
  a.btn {
    display: inline-block; margin-top: 14px; padding: 8px 14px; border-radius: 9px;
    background: #1f6feb; color: #fff; text-decoration: none; font-size: 14px;
  }
  .tip { margin-top: 14px; font-size: 12px; color: #6b7280; }
</style>
</head>
<body>
<div class="card">
  <h1>📍 正在获取你的位置</h1>
  <p>浏览器会弹出定位授权，允许后会自动回到 AroundMe，并把这个坐标设为搜索中心。</p>
  <div id="status" class="status">正在定位…</div>
  <p id="detail"></p>
  <a id="back" class="btn" href="#" style="display:none">回到 AroundMe</a>
  <p class="tip">
    定位不准是正常的：室内、Wi-Fi 定位误差可能到几百米。也可以回到页面后
    直接选区域或粘贴坐标。坐标只在本机使用，不会上传到别的地方。
  </p>
</div>
<script>
  const RETURN_URL = __RETURN_URL__;
  const status = document.getElementById('status');
  const detail = document.getElementById('detail');
  const back = document.getElementById('back');
  back.href = RETURN_URL;

  function backToApp(lat, lng, accuracy) {
    const url = new URL(RETURN_URL, window.location.href);
    url.searchParams.set('lat', lat);
    url.searchParams.set('lng', lng);
    if (accuracy) { url.searchParams.set('acc', accuracy); }
    status.textContent = '已定位，正在返回…';
    window.location.replace(url.toString());
  }

  function failed(message) {
    status.textContent = '定位失败：' + message;
    status.className = 'status err';
    detail.innerHTML = '可以直接回到页面，用侧边栏的「或选区域」/「或粘贴坐标」继续。';
    back.style.display = 'inline-block';
  }

  document.getElementById('back').addEventListener('click', function (event) {
    if (back.getAttribute('href') === '#') { event.preventDefault(); }
  });

  if (!navigator.geolocation) {
    failed('这个浏览器不支持定位');
  } else if (!window.isSecureContext) {
    failed('当前地址不是安全上下文，浏览器不允许定位（请用 127.0.0.1 或 https）');
  } else {
    navigator.geolocation.getCurrentPosition(function (pos) {
      const lat = pos.coords.latitude.toFixed(6);
      const lng = pos.coords.longitude.toFixed(6);
      const acc = Math.round(pos.coords.accuracy);
      status.textContent = '定位成功：' + lat + ', ' + lng +
        '（精度约 ' + acc + ' 米）';
      backToApp(lat, lng, acc);
    }, function (err) {
      const names = { 1: '你拒绝了定位授权', 2: '暂时拿不到位置', 3: '定位超时' };
      failed((names[err.code] || err.message) + '（' + err.message + '）');
    }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 0 });
  }
</script>
</body>
</html>
"""
