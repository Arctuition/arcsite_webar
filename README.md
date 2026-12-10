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

### Flutter SDK `flutter/arcsite_ar_player`

接入和用法见 [arcsite_ar_player README](flutter/arcsite_ar_player/README.md)。

### Web SDK `web/arcsite_ar_player`

接入和用法见 [@arctuition/ar-player README](web/arcsite_ar_player/README.md)。

## Deck AI render 接口

`app/deck_render.py` 提供照片里放 deck 的两个接口（analyze、render）。接口形状、新老两种流程怎么区分，见 [tuning/README.md](tuning/README.md) 的“接口形状”一节，接入和移植以那一节为准。
