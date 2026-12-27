研修会のお知らせを1枚で作って

研修会のお知らせを作りました（日程や場所はダミーです）。

```html
<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>防災研修会のお知らせ</title>
<style>
  body { margin: 0; padding: 32px; background: #eef4fb; color: #1d2b3a; font-family: sans-serif; line-height: 1.8; }
  .sheet { max-width: 640px; margin: 0 auto; background: #fff; border-radius: 16px; overflow: hidden; }
  .top { padding: 32px; background: linear-gradient(120deg, #1656b8, #17a2a2); color: #fff; }
  .top p { margin: 0; }
  h1 { margin: 4px 0 0; font-size: 30px; line-height: 1.4; }
  .main { padding: 24px 32px 32px; }
  .facts { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin: 20px 0; }
  .fact { padding: 12px 16px; background: #eef4fb; border-radius: 10px; }
  .fact b { display: block; font-size: 18px; }
  h2 { margin: 24px 0 8px; font-size: 18px; color: #1656b8; }
  table { width: 100%; border-collapse: collapse; }
  td { padding: 8px 4px; border-bottom: 1px solid #d5e0ec; }
  td:first-child { width: 8em; font-weight: bold; }
  .note { margin-top: 20px; padding: 12px 16px; background: #fff4d6; border-radius: 10px; }
</style>
</head>
<body>
<div class="sheet">
  <div class="top"><p>職員向け</p><h1>防災研修会のお知らせ</h1></div>
  <div class="main">
    <p>地震が起きたときの最初の1時間に何をするかを、実習を交えて学びます。</p>
    <div class="facts">
      <div class="fact">日にち<b>5月20日（木）</b></div>
      <div class="fact">場所<b>大会議室</b></div>
      <div class="fact">定員<b>60人</b></div>
    </div>
    <h2>当日の流れ</h2>
    <table>
      <tr><td>13:30</td><td>受付</td></tr>
      <tr><td>14:00</td><td>講義「最初の1時間にすること」</td></tr>
      <tr><td>15:00</td><td>実習（けがの手当て、担架の使い方）</td></tr>
      <tr><td>16:30</td><td>終了</td></tr>
    </table>
    <div class="note"><b>申込み</b>：5月10日までに、所属ごとにまとめて担当へ連絡してください。</div>
  </div>
</div>
</body>
</html>
```

日程や定員を変えるときは、変えたい点を教えてください。
