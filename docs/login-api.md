# 接口登录（二维码 / 短信验证码 / 滑块）

原型代码：`app/netease_crypto.py`（weapi/eapi 加密）、
`app/netease_login.py`（接口客户端）、
`app/netease_login_flow.py`（流程状态机）。
浏览器登录（`app/browser/login.py`）保留为兜底。

## 签名/加密

所谓“签名验证”是参数加密，密钥硬编码在官方前端 JS：

- **weapi**：JSON 先用固定密钥 `0CoJUm6Qyw8W8jud` 做 AES-128-CBC
  （IV `0102030405060708`），再用随机 16 位密钥加密第二层得 `params`；
  随机密钥逆序后 RSA 无填充运算得 256 位十六进制 `encSecKey`。
  请求带 cookie 中的 `__csrf` 作为 `csrf_token`（URL 与参数各一份）。
- **eapi**：`digest = MD5("nobody"+路径+"use"+JSON+"md5forencrypt")`，
  明文 `路径-36cd479b6b5-JSON-36cd479b6b5-digest` 用固定密钥
  `e82ckenh8dichen8` 做 AES-128-ECB，转大写十六进制得 `params`，
  参数里带客户端 `header`（os/appver/osver/deviceId）。

## 二维码登录

1. `qr_unikey` 取 unikey（weapi `/login/qrcode/unikey` 或
   eapi `/api/login/qrcode/unikey`），扫码链接
   `https://music.163.com/login?codekey=<unikey>`，本地生成二维码图。
2. `qr_check` 轮询：800 过期 / 801 等待扫码 / 802 已扫待确认 /
   803 成功（cookie 里有 `MUSIC_U`）/ 8821 风控要求验证码 SDK。
3. 刷新 = 重新取 unikey（实测旧 key 当时仍返回 801，未立即作废，
   整合时以最新 key 为准）；过期（800）自动刷新，
   `QrLoginFlow.max_refresh` 限制次数，避免无限刷码触发风控。

实测（2026-12-23 凌晨，境外出口 IP）：weapi 与 eapi 均可拿到
unikey（code 200）、轮询返回 801。weapi 偶发请求超时（国内接口
经境外出口间歇断连），正式整合必须带重试；eapi 当次一次成功。
2026-12-23 凌晨实测完整流程：生成二维码图正常；刷新后新 key 不同、旧 key 当时仍 801；新 key 未扫码轮询约 312 秒（约 5 分钟）后返回 800 过期。扫码确认后是 803 还是 8821 需真人扫码验证，未测。

## 短信验证码登录

- 发码：weapi `/sms/captcha/sent`（cellphone、ctcode）
- 校验：weapi `/sms/captcha/verify`（cellphone、ctcode、captcha）
- 登录：weapi `/login/cellphone`（phone、captcha、countrycode、
  rememberLogin）
- `SmsLoginFlow` 带 60 秒发码冷却，防重复发码触发风控。
- 发码会真实发短信，整合时只能由用户在 Web 界面主动触发，
  验证码不要经聊天工具传递。

## 滑块验证码

接口登录本身不弹滑块；滑块出现在两处：

1. **浏览器密码登录**（现有实现 `app/browser/login.py:solve_slider`）：
   易盾滑块，ddddocr `slide_match` 识别位移优先、OpenCV 模板匹配
   兜底、人类轨迹拖动；失败后等易盾重绘再重试（最多 3 次），
   仍失败降级扫码。这套已在生产路径上，接口登录不替代它。
2. **风控 8821**：接口登录被要求走网易验证码 SDK 时，服务端
   下发 captchaId。纯接口链路已逆向并落地原型
   （`app/yidun_slider.py`），但 check 阶段的环境评分还没过，
   暂时不能替代浏览器方案（见下）。

### 易盾滑块接口原型（2026-12-23 实测）

链路：`getconf`（dt/ac/ir/resources）-> `get` 拉背景图/拼图
-> `check` 提交轨迹拿 validate。关键参数生成已从 core 2.28.5
resources JS 逆出并移植到 Python，与 JS 输出逐字节对照一致：

- `cb`：32 位随机串在固定位置塞入校验码，再过 SDK 自研 aes
  编码（随机种子 + CRC32 hex + 64 字节分块变换 + 私有 base64）。
  cb 格式不对服务端直接 error 100（param check error），
  这是之前拉不到图的原因。
- `fp`（window.gdxidpyhxde，watchman 采集）：拉图阶段不校验，
  空值也能拉到图；真实 SDK 走 v3/get 并带 dt/irToken/fp。
- `check` 的 data：`{d, m, p, f, ext}`，轨迹点
  `[dragX, dragY, elapsedMs, isTrusted]` 逐点 xorEncode(token)
  后采样 50 个再 aes；p 是位移百分比，f 是原始轨迹，
  ext 是按下次数与轨迹长度。
- 实测状态：getconf/get 均 200 并拿到图与 token；check 能打通
  （error 0）但 result 持续 false（ddddocr 位移、多种偏移、
  带 dt/irToken/fp 变体都试过）。判断是轨迹/环境指纹评分
  没过，不是参数格式问题。validate 还没拿到，整合前不要把
  这条路当可用登录方式；8821 仍降级浏览器滑块/扫码。

## 整合计划（待确认）

1. Web 界面加“扫码登录”入口：后端生成二维码推前端，轮询状态，
   803 后把 cookie 写入账号存储（与浏览器登录同一套）。
2. 短信登录入口：界面填手机号发码、填验证码登录。
3. 接口登录失败/8821 自动降级现有浏览器登录。
4. 所有接口请求带重试（境外出口断连），cookie 不写日志。

### SDK 真拖对照（2026-12-23 补充）

完整 Yidun SDK 在 jsdom 中可跑通：生成 fp、v3/get 拉图、模拟拖动触发 v3/check。
用 ddddocr 位移真拖 3 次，onVerify 均为 300 unpass；SDK 的 check 参数与本原型一致
（width=320、type=2、data 含 d/m/p/f/ext，另带 dt）。即使用真 SDK 在非真实浏览器
环境也过不了，进一步指向轨迹/环境指纹评分；纯接口或 jsdom 路径暂不能替代真实浏览器滑块。
