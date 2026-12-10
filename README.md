# ArcSite Web AR

## 模块设计

```
arcsite_webar/
├── app/                      后端
├── static/                   网页
├── shared/quicklook/         共享模块
├── assets/fence/             Fence 用的围栏部件（拷自 iOS）
├── tuning/                   Deck 照片渲染的调参代码和提示词
├── generated/                生成的模型缓存（不进 git）
├── flutter/arcsite_ar_player Flutter SDK
└── web/arcsite_ar_player     Web SDK（npm 包）
```

### 本地运行

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 5001 --reload
```

- Python 3.14，依赖版本见 `requirements.txt`。
- 环境变量（也可写在项目根目录的 `.env` 里）：
  - `GEMINI_API_KEY`：Deck 照片渲染需要，不填其他功能照常。
  - `WEBAR_PUBLIC_URL`：可选，分享链接和二维码用的地址；不填时用本机局域网 IP。
- 手机测试：手机和电脑连同一个 Wi-Fi，扫电脑页面上的二维码打开。Android 的 AR 需要 HTTPS；iOS 的 AR Quick Look 只能在真机上看，模拟器显示不了 3D。

### 网页入口

`/` 是入口页，分两个模块：`/deck`（Deck，原来的首页）和 `/fence`（Fence）。以前直接用 `/` 打开 Deck 的链接，现在会先进入口页。

### Deck 模块

- 流程：选样式 → 设计尺寸和离地高度（可选独立平台、角落热水浴缸）→ 放楼梯 → 预览（AR Preview、Show in Photo）→ 在照片里看效果。
- 照片里放 deck 的接口见下面「Deck AI render 接口」。

### Fence 模块

- 流程：选院子尺寸（30′×30′、50′×50′、70′×70′、50′×100′）→ 选围栏类型（Wood / Vinyl Privacy）和高度（4/5/6/8 ft）→ 预览。
- 预览可切换「One section」（最小单元：两根柱子夹一块板，6 ft）和「Whole fence」（围住整个院子）。
- 模型由 `app/fence.py` 用 iOS 的围栏部件拼装（`assets/fence/`，拷自 arcsite_ios `Classes/ARFence/FenceModels` 的 WoodCedarPrivacyV1、VinylPrivacyV1，以及 WoodPinePrivacyV1 的贴图）。
- 材质：Wood 有 Cedar / Pine / Redwood / Weathered / Walnut，Vinyl 有 White / Almond / Tan / Gray。USDZ 把全部材质做成 `Material` variant set（同苹果 baseball glove 示例），AR Quick Look 里可直接切换；Android 没有这种菜单，每种材质各出一个 GLB，在页面上选。
- 高度：USDZ 里还有一组并列的 `Height` variant set（H4ft / H5ft / H6ft / H8ft），默认是页面上选的高度，靠竖向缩放实现，不增加文件大小。Quick Look 会隐藏以数字开头的选项名（如 `4ft`），菜单按字母顺序排列，也不认 variant 里切换的可见性，所以名字用字母开头、能按高度排序，高度用缩放实现。
- 接口：`POST /api/fences` 返回各材质的 `usdz_url` / `glb_url`，即 `/fence-models/{id}/{材质}.usdz|glb`。模型在第一次下载时生成，缓存在 `generated/fence/`。

### Flutter SDK `flutter/arcsite_ar_player`

接入和用法见 [arcsite_ar_player README](flutter/arcsite_ar_player/README.md)。

### Web SDK `web/arcsite_ar_player`

接入和用法见 [@arctuition/ar-player README](web/arcsite_ar_player/README.md)。

## Deck AI render 接口

`app/deck_render.py` 提供照片里放 deck 的两个接口（analyze、render）。接口形状、新老两种流程怎么区分，见 [tuning/README.md](tuning/README.md) 的“接口形状”一节，接入和移植以那一节为准。
