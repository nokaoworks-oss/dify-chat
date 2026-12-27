備品の貸出を見直す提案を、説明用のスライドにして

5枚のスライドにしました（内容と数字はすべてダミーです）。下のボタンで右側に開いて確認してから、右上の保存ボタンで PowerPoint にできます。

```html
<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<title>備品貸出の見直し</title>
<style>
  body { margin: 0; background: #dfe5ec; color: #1d2b3a; font-family: Meiryo, sans-serif; }
  .slide { width: 1280px; height: 720px; padding: 56px 72px; background: #fff; }
  .slide h2 { margin: 0 0 8px; font-size: 38px; color: #12355b; }
  .lead { margin: 0 0 32px; font-size: 22px; color: #51617a; }
  .page { position: absolute; right: 40px; bottom: 24px; font-size: 16px; color: #8a97a8; }

  .cover { padding: 0; background: linear-gradient(120deg, #12355b, #1f7a8c); color: #fff; }
  .cover .words { position: absolute; left: 88px; top: 210px; width: 640px; }
  .cover .tag { display: inline-block; padding: 6px 18px; border-radius: 99px; background: #ffb703; color: #3d2c00; font-size: 20px; font-weight: bold; }
  .cover h1 { margin: 24px 0 16px; font-size: 56px; line-height: 1.35; }
  .cover p { margin: 0; font-size: 24px; color: #d5e8ef; }
  .cover svg { position: absolute; right: 72px; top: 150px; width: 400px; height: 400px; }

  .two { display: grid; grid-template-columns: 380px 1fr; gap: 40px; }
  .card { margin-bottom: 18px; padding: 18px 24px; border-left: 8px solid #1f7a8c; border-radius: 4px; background: #eef5f7; font-size: 20px; }
  .card b { display: block; font-size: 40px; line-height: 1.3; color: #12355b; }
  .card.warn { border-color: #d1495b; background: #fceef0; }
  .card.warn b { color: #b02a3d; }

  .three { display: grid; grid-template-columns: repeat(3, 1fr); gap: 28px; }
  .box { height: 380px; padding: 28px; box-sizing: border-box; border: 2px solid #d5dee8; border-radius: 20px; }
  .num { width: 56px; height: 56px; border-radius: 50%; background: #1f7a8c; color: #fff; font-size: 26px; font-weight: bold; line-height: 56px; text-align: center; }
  .box h3 { margin: 20px 0 12px; font-size: 26px; }
  .box p { margin: 0; font-size: 20px; line-height: 1.8; }

  .steps { display: flex; align-items: center; gap: 14px; margin-top: 40px; }
  .step { flex: 1; padding: 28px 16px; border-radius: 18px; background: #12355b; color: #fff; font-size: 24px; text-align: center; }
  .step small { display: block; margin-top: 8px; font-size: 17px; color: #bcd3e6; }
  .step.new { background: #ffb703; color: #3d2c00; }
  .step.new small { color: #5e4700; }
  .arrow { font-size: 32px; color: #1f7a8c; }
  .slide ul { margin: 40px 0 0; padding-left: 32px; font-size: 24px; line-height: 2; }

  table { width: 100%; border-collapse: collapse; font-size: 22px; }
  th { padding: 14px 18px; background: #12355b; color: #fff; text-align: left; }
  td { padding: 14px 18px; border-bottom: 1px solid #cbd5e0; }
  td:nth-child(3) { text-align: center; }
  tr:nth-child(even) td { background: #f3f7fa; }
  .ask { margin-top: 32px; padding: 20px 28px; border-radius: 14px; background: #fff3d1; font-size: 24px; }
</style>
</head>
<body>

<section class="slide cover">
  <div class="words">
    <span class="tag">提案</span>
    <h1>備品の貸出を<br>もっと簡単に</h1>
    <p>申請から返却までを1つの画面で</p>
  </div>
  <svg viewBox="0 0 400 400" role="img" aria-label="箱とチェックの絵">
    <circle cx="200" cy="200" r="190" fill="#ffffff" fill-opacity=".12"/>
    <path d="M200 90L310 145L200 200L90 145z" fill="#ffd166"/>
    <path d="M90 145L200 200V320L90 265z" fill="#ffb703"/>
    <path d="M310 145L200 200V320L310 265z" fill="#e09a00"/>
    <circle cx="300" cy="290" r="56" fill="#2a9d8f"/>
    <path d="M274 292L294 312L328 270" fill="none" stroke="#fff" stroke-width="13" stroke-linecap="round" stroke-linejoin="round"/>
  </svg>
</section>

<section class="slide">
  <h2>貸出は半年で2倍以上に増えた</h2>
  <p class="lead">件数が増え、返却の遅れも目立つようになっています。</p>
  <div class="two">
    <div>
      <div class="card">半年の合計<b>168件</b></div>
      <div class="card">最も多い月<b>9月 42件</b></div>
      <div class="card warn">返却の遅れ<b>7件</b></div>
    </div>
    <svg viewBox="0 0 700 400" font-size="18" text-anchor="middle" role="img" aria-label="月ごとの貸出件数。4月18件から9月42件まで増えた">
      <path d="M40 40H690M40 120H690M40 200H690M40 280H690" stroke="#dde4ec"/>
      <g fill="#1f7a8c"><rect x="70" y="216" width="66" height="144" rx="6"/><rect x="175" y="184" width="66" height="176" rx="6"/><rect x="280" y="152" width="66" height="208" rx="6"/><rect x="385" y="112" width="66" height="248" rx="6"/><rect x="490" y="128" width="66" height="232" rx="6"/></g>
      <rect x="595" y="24" width="66" height="336" rx="6" fill="#ffb703"/>
      <path d="M40 360H690" stroke="#51617a" stroke-width="2"/>
      <g fill="#1d2b3a"><text x="103" y="206">18</text><text x="208" y="174">22</text><text x="313" y="142">26</text><text x="418" y="102">31</text><text x="523" y="118">29</text><text x="628" y="16">42</text>
      <text x="103" y="388">4月</text><text x="208" y="388">5月</text><text x="313" y="388">6月</text><text x="418" y="388">7月</text><text x="523" y="388">8月</text><text x="628" y="388">9月</text></g>
    </svg>
  </div>
  <div class="page">2</div>
</section>

<section class="slide">
  <h2>困っていることは3つ</h2>
  <p class="lead">担当と借りる側の両方に、手間がかかっています。</p>
  <div class="three">
    <div class="box"><div class="num">1</div><h3>空きが分からない</h3><p>電話で確かめるため、<b>1件あたり10分</b>ほどかかる。担当が不在だと翌日になる。</p></div>
    <div class="box"><div class="num">2</div><h3>申請書が紙のまま</h3><p>押印のために持ち回るので、承認まで<b>平均2日</b>かかっている。</p></div>
    <div class="box"><div class="num">3</div><h3>返却を忘れやすい</h3><p>期限の前に知らせるしくみがなく、担当が<b>1件ずつ連絡</b>している。</p></div>
  </div>
  <div class="page">3</div>
</section>

<section class="slide">
  <h2>新しい流れ</h2>
  <p class="lead">黄色の部分が、今回新しくなるところです。</p>
  <div class="steps">
    <div class="step new">空きを見る<small>画面で確認</small></div><div class="arrow">▶</div>
    <div class="step new">申請する<small>入力は3項目</small></div><div class="arrow">▶</div>
    <div class="step">承認する<small>担当が当日中に</small></div><div class="arrow">▶</div>
    <div class="step">受け取る<small>これまでどおり</small></div><div class="arrow">▶</div>
    <div class="step new">返す<small>前日にお知らせ</small></div>
  </div>
  <ul>
    <li>電話での確認がなくなり、<b>1か月で約5時間</b>を減らせる見込み</li>
    <li>紙の申請書は、当面の間は残す</li>
    <li>使い方の説明会を2回開く</li>
  </ul>
  <div class="page">4</div>
</section>

<section class="slide">
  <h2>進め方とお願い</h2>
  <p class="lead">3か月で準備し、4か月目から始めます。</p>
  <table>
    <tr><th>時期</th><th>すること</th><th>担当</th></tr>
    <tr><td>1か月目</td><td>備品の一覧を整え、画面の案を作る</td><td>総務</td></tr>
    <tr><td>2か月目</td><td>1つの所属で試し、意見を集める</td><td>総務、試す所属</td></tr>
    <tr><td>3か月目</td><td>直したうえで、説明会を開く</td><td>総務</td></tr>
    <tr><td>4か月目</td><td>すべての所属で始める</td><td>全所属</td></tr>
  </table>
  <div class="ask"><b>お願い</b>：試しに使っていただける所属を、1つ決めてください。</div>
  <div class="page">5</div>
</section>

</body>
</html>
```

直したいところがあれば、「3枚目を2つにまとめて」のように教えてください。
