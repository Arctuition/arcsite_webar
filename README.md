# Deck Web AR

## 模块设计

```
arcsite_webar/
├── app/                      后端
├── static/                   网页
├── shared/quicklook/         共享模块
├── flutter/arcsite_ar_player Flutter SDK
└── web/arcsite_ar_player     Web SDK（npm 包）
```

### 网页入口

`/` 是入口页，分两个模块：`/deck`（Deck，原来的首页）和 `/fence`（Fence）。

### Fence 模块

- 流程：选院子尺寸（30′×30′、50′×50′、70′×70′、50′×100′）→ 选围栏类型（Wood / Vinyl Privacy）和高度（4/5/6/8 ft）→ 预览。
- 预览可切换「One section」（最小单元：两根柱子夹一块板，6 ft）和「Whole fence」（围住整个院子）。
- 模型由 `app/fence.py` 用 iOS 的围栏部件拼装（`assets/fence/`，拷自 arcsite_ios `Classes/ARFence/FenceModels` 的 WoodCedarPrivacyV1、VinylPrivacyV1，以及 WoodPinePrivacyV1 的贴图）。
- 材质：Wood 有 Cedar / Pine / Redwood / Weathered / Walnut，Vinyl 有 White / Almond / Tan / Gray。USDZ 把全部材质做成 `Material` variant set（同苹果 baseball glove 示例），AR Quick Look 里可直接切换；Android 没有这种菜单，每种材质各出一个 GLB，在页面上选。
- 接口：`POST /api/fences` 返回各材质的 `usdz_url` / `glb_url`，模型在第一次下载时生成，缓存在 `generated/fence/`。

### Flutter SDK `flutter/arcsite_ar_player`

接入和用法见 [arcsite_ar_player README](flutter/arcsite_ar_player/README.md)。

### Web SDK `web/arcsite_ar_player`

接入和用法见 [@arctuition/ar-player README](web/arcsite_ar_player/README.md)。

## Deck AI render 接口

`app/deck_render.py` 提供照片里放 deck 的两个接口（analyze、render）。接口形状、新老两种流程怎么区分，见 [tuning/README.md](tuning/README.md) 的“接口形状”一节，接入和移植以那一节为准。
