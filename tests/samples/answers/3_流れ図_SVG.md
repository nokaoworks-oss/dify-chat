備品を借りる手続きを図にして

備品を借りるときの流れを図にしました（内容はダミーです）。

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 560" width="640" height="560" font-family="sans-serif" font-size="16" text-anchor="middle">
  <defs>
    <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto"><path d="M0 0L10 5L0 10z" fill="#51617a"/></marker>
  </defs>
  <g fill="none" stroke="#51617a" stroke-width="2" marker-end="url(#arrow)">
    <path d="M220 76V116"/>
    <path d="M220 176V216"/>
    <path d="M220 316V376"/>
    <path d="M330 266H436"/>
    <path d="M530 236V146H336"/>
    <path d="M220 436V476"/>
  </g>
  <rect x="110" y="20" width="220" height="56" rx="28" fill="#2458e6"/>
  <text x="220" y="54" fill="#fff">借りたい備品を決める</text>
  <rect x="110" y="120" width="220" height="56" rx="10" fill="#dbe6ff"/>
  <text x="220" y="154" fill="#1c2a63">申請書を出す</text>
  <path d="M220 218L330 266L220 314L110 266z" fill="#ffe9b0"/>
  <text x="220" y="272" fill="#5a4300">空きはあるか</text>
  <rect x="440" y="238" width="180" height="56" rx="10" fill="#ffd9d2"/>
  <text x="530" y="272" fill="#7c2113">日にちを変える</text>
  <rect x="110" y="380" width="220" height="56" rx="10" fill="#d2f2e2"/>
  <text x="220" y="414" fill="#0d4639">担当が承認する</text>
  <rect x="110" y="480" width="220" height="56" rx="28" fill="#0b7a55"/>
  <text x="220" y="514" fill="#fff">受け取る</text>
  <g fill="#51617a" font-size="14"><text x="382" y="256">ない</text><text x="244" y="350">ある</text></g>
</svg>
```

空きがないときは、日にちを変えて申請書を出し直します。
