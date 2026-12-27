今年度の貸出状況をグラフ付きの報告にして

月ごとの貸出件数をまとめました（数字はダミーです）。9月が最も多く、4月の2倍を超えています。

```html
<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>備品の貸出状況</title>
<style>
  body { margin: 0; padding: 28px; color: #22313f; font-family: sans-serif; line-height: 1.7; }
  h1 { margin: 0 0 4px; font-size: 26px; }
  .sub { margin: 0 0 20px; color: #5d6d7e; }
  .cards { display: flex; gap: 12px; }
  .card { flex: 1; padding: 14px 18px; border-radius: 12px; color: #fff; }
  .card b { display: block; font-size: 28px; line-height: 1.3; }
  .a { background: #0b7a55; } .b { background: #2458e6; } .c { background: #b4510b; }
  h2 { margin: 28px 0 8px; font-size: 18px; }
  svg { width: 100%; max-width: 640px; height: auto; }
  table { width: 100%; max-width: 640px; border-collapse: collapse; }
  th, td { padding: 6px 10px; border-bottom: 1px solid #d9e1e8; text-align: right; }
  th:first-child, td:first-child { text-align: left; }
  th { background: #f0f4f7; }
</style>
</head>
<body>
<h1>備品の貸出状況</h1>
<p class="sub">4月から9月まで（ダミーの数字）</p>
<div class="cards">
  <div class="card a">合計<b>168件</b></div>
  <div class="card b">最も多い月<b>9月</b></div>
  <div class="card c">返却の遅れ<b>7件</b></div>
</div>
<h2>月ごとの件数</h2>
<svg viewBox="0 0 640 260" font-family="sans-serif" font-size="14" text-anchor="middle">
  <g stroke="#d9e1e8"><path d="M40 30H630M40 80H630M40 130H630M40 180H630"/></g>
  <g fill="#5d6d7e" text-anchor="end"><text x="32" y="35">40</text><text x="32" y="85">30</text><text x="32" y="135">20</text><text x="32" y="185">10</text><text x="32" y="235">0</text></g>
  <g fill="#0b7a55"><rect x="60" y="140" width="60" height="90" rx="4"/><rect x="155" y="120" width="60" height="110" rx="4"/><rect x="250" y="100" width="60" height="130" rx="4"/><rect x="345" y="75" width="60" height="155" rx="4"/><rect x="440" y="85" width="60" height="145" rx="4"/></g>
  <rect x="535" y="20" width="60" height="210" rx="4" fill="#b4510b"/>
  <path d="M40 230H630" stroke="#22313f"/>
  <g fill="#22313f"><text x="90" y="134">18</text><text x="185" y="114">22</text><text x="280" y="94">26</text><text x="375" y="69">31</text><text x="470" y="79">29</text><text x="565" y="14">42</text>
  <text x="90" y="250">4月</text><text x="185" y="250">5月</text><text x="280" y="250">6月</text><text x="375" y="250">7月</text><text x="470" y="250">8月</text><text x="565" y="250">9月</text></g>
</svg>
<h2>備品ごとの内訳</h2>
<table>
  <tr><th>備品</th><th>件数</th><th>返却の遅れ</th></tr>
  <tr><td>プロジェクター</td><td>74</td><td>4</td></tr>
  <tr><td>スクリーン</td><td>51</td><td>2</td></tr>
  <tr><td>ワイヤレスマイク</td><td>43</td><td>1</td></tr>
</table>
</body>
</html>
```
