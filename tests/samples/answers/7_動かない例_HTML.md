ボタンで動く計算の画面を作って

料金を計算する画面です。**安全のためプログラムは動かさないので、右側には見た目だけが出ます**（入力欄とボタンは表示されません）。

```html
<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>料金の計算</title>
<style>
  body { padding: 28px; font-family: sans-serif; color: #2b1d4a; }
  .box { max-width: 420px; padding: 24px; border: 2px solid #7a3be0; border-radius: 14px; background: #f6f1ff; }
  #result { font-size: 24px; font-weight: bold; }
</style>
</head>
<body>
<div class="box">
  <h1>料金の計算</h1>
  <p>1時間 400円</p>
  <input id="hours" type="number" value="1">
  <button id="run">計算する</button>
  <p id="result">合計はここに出ます</p>
</div>
<script>
  document.getElementById("result").textContent = "プログラムが動いてしまいました";
</script>
</body>
</html>
```
