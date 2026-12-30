# Deck 照片效果图：一步出图调试

把画布上设计好的 deck 画进房主照片，一次模型调用完成，不再先分析照片、也不需要房主选位置。这里是调 prompt 和选模型用的工具和结果。

## 当前结论（2026-11-23）

- 模型：`gpt-image-2.6-sunburst`（OpenAI `images/edits`，`quality=high`，`input_fidelity=high`）。Gemini 3 Pro / 3.1 Flash 会改机位、换房子或丢 L 形，分数低一截。
- Prompt：`prompts/v4.txt`。
- 输入，按顺序：
  1. 房主照片；
  2. 画布 3D 视图离屏渲染的三张参考图（1280×960 PNG）：俯视（正交，房子在上）、左前斜（方位 -45°、俯角 40°）、右前斜（方位 +45°、俯角 40°）；
  3. 由 deck JSON 生成的几行文字（`describe.py`：尺寸、L 形每段的宽和深、楼梯从哪段下、栏杆、家具清单和位置）；
  4. 风格文案（`styles.json`，来自 Yuki 的 Deck Styles，去掉了房子、尺寸、家具清单和镜头）。
- 画幅：OpenAI 只出 3:2 / 2:3 / 1:1。先把照片用模糊延伸补边到输出比例，出图后按原位置裁回（`providers.py` 的 `_pad_to` / `_crop`），房子不会被裁或拉近。
- 耗时：每张 1–3 分钟，后端要异步出图。
- 安全审核：带图库水印的照片会被 OpenAI 拒。

| 场景 | 结果（6 项各 0–2 分） |
| --- | --- |
| 大斜角后院 | 2 个风格 × 2 次都 12/12；另外 3 个风格也全对 |
| 替换已有 deck | 5 个风格都对：原位替换、L 形、楼梯、家具、风格 |
| 房子正面（带车库） | 8–9：家具和风格对，deck 会压到车库门一角，正面看不出 L 形 |

## 用法

```sh
.venv/bin/python -m tuning.run --prompt v4 --models gpt-image-2.6-sunburst \
    --styles english-country-cottage modern-minimalist --repeat 2
```

- `photos/`（不提交）：测试照片，`<名字>.jpg`。
- `refs/<style>/{top,left-front,right-front}.png`：示例 deck 在各风格下的三张参考图。
- `deck.json`：示例 deck（L 形，热水池 + 两个火盆），画布导出格式。
- `out/<run>/`（不提交）：每格一张图、`run.json`（prompt 原文、耗时、错误）和对比页 `index.html`。
- 密钥只从环境变量 `OPENAI_API_KEY` / `GEMINI_API_KEY` 读，不打印。

## 接口形状（2026-12-10，接入和移植以这一节为准）

一句话：**同两个接口，两种流程，由 `analyze` 请求里的 `one_shot` 决定。** 不带 `one_shot`（或带 `false`）走两步流程，请求和返回与以前完全一样；带 `one_shot: true` 走一次出图流程。deck 页面（React，arcsite_x 的 `web/deck-ai-render-v9`，tag `v9-1210.1`）固定带 `true`；在它之前的页面都不带，所以**没带时必须走两步流程**，不能把一次出图当默认值，否则老页面出图会报错。服务端不认识 `one_shot` 时（多余字段被忽略、返回里没有 `views`），新页面会自动按两步流程画图。

下面每个字段都有两种写法：webar 这里图片直接放在请求里（base64）；线上（cloudservice 的 deck photo 接口）图片先上传，请求里放 `file_key`。除此之外两边字段名、含义相同。“页面发的”一栏是 React 页面实际发出的字段，取自 `x_web_app/react_app/src/canvas/deck/aiRender/`。

### analyze 请求

| 含义 | webar `POST /api/deck/analyze` | 页面发给线上的 `analyze` |
|---|---|---|
| 照片 | `photo`（base64 JPEG） | `photo_key` |
| deck 数据（引擎导出的 `DeckPhotoDeck.json`） | `deck` | `deck` |
| 走哪个流程 | `one_shot`：bool，可不带 | `one_shot`：bool，可不带 |
| 图纸里其余的 deck（只在一次出图，可不带，见下面“多个 deck”） | `others`：`[{deck, at, turn_deg}]` | 还没有 |
| 图纸 | 无 | `project_uuid`、`drawing_uuid` |

### analyze 返回

| 字段 | 两步流程（没带 `one_shot`） | 一次出图（`one_shot: true`） |
|---|---|---|
| `width`、`height`、`camera` | 照片的尺寸，照片的相机 | **引擎要画的那张图**的尺寸和相机：照片装不下 deck 时是扩大后的画幅，不是照片的尺寸 |
| `light` | 有时有：照片里的太阳方向，画图时用它 | 相同 |
| `bare_edges` | 有时有：贴房子的边，画图时这些边不画栏杆 | 相同 |
| `wall` | 墙和贴法的说明 | 相同 |
| `detail` | 有时有：特写相机 | **不返回** |
| `views` | **不返回**（线上是 `null`） | `[{name, camera, width, height}]`，`name` 为 `front`、`left`、`right` |

webar 另外返回 `job`（线上是 `id`，异步，用 `analysis` 轮询到 `done`）和 `seconds`。

### 页面按 analyze 的返回画图

| 图 | 两步流程 | 一次出图 |
|---|---|---|
| deck 单独一张 | 按 `camera`、`width` × `height` | 相同 |
| deck 连地面一张 | 同一相机，显示地面 | **不画** |
| 特写一张 | 有 `detail` 时按它画 | **不画** |
| 高视角 | 无 | `views` 里每项按它自己的 `camera`、`width` × `height` 各画一张 |

每张都是透明底 PNG，隐藏房子和地下部分，有 `light` 时用它的光，有 `bare_edges` 时这些边不画栏杆。一次出图的三张高视角少一张，render 就拒绝（webar 回 400）。

### render 请求

| 含义 | webar `POST /api/deck/render` | 页面发给线上的 `render` |
|---|---|---|
| 哪次分析 | `job` | `analysis_id` |
| deck 单独一张 | `deck_png` | `deck_key` |
| deck 连地面（只在两步流程，必带） | `ground_png` | `ground_key` |
| 特写（只在两步流程，可不带） | `detail_png` | `detail_key` |
| 高视角（只在一次出图，三张都要） | `views`：`{"front": base64, "left": …, "right": …}` | `views`：`{"front": file_key, "left": …, "right": …}` |
| 风格 | `style` | `style` |
| 图纸 | 无 | `project_uuid`、`drawing_uuid` |

走哪个流程由那次分析决定，render 请求里不再带 `one_shot`：分析是一次出图的，render 必须带 `views`、不需要 `ground_png` 和 `detail_png`；分析是两步的，render 必须带 `ground_png`。

### render 返回

| 字段 | 两步流程 | 一次出图 |
|---|---|---|
| 效果图 | 和照片一样大 | 扩过图时是扩大后的画幅，比照片大 |
| `prompt_version` | `p2e2`；独立 deck 站在空地上是 `p2e2g` | `deck-build-v10` |

webar 把图放在 `image`（base64 JPEG）里直接返回，另有 `width`、`height`、`seconds`、`model`、`prompt`；线上是异步的，用 `rendering` 轮询。

### 验证到哪一步

2026-12-10 在 React 页面里连本地 webar，带 `one_shot: true` 和不带各出过一张图，请求的字段就是上面两列 webar 的写法。页面发给线上的那一列只有单元测试，还没有对着支持一次出图的线上后端跑过。

## 多个 deck（2026-12-30，只在一次出图流程；本地分支 `deck-multi-deck`，页面和线上后端都还没接）

图纸上有几个 deck，就都画进同一张效果图。`analyze` 请求多一个可不带的 `others`，不带时和以前逐字节相同（平面图、提示词、高视角相机都有离线测试对照）。

| 字段 | 含义 |
| --- | --- |
| `deck` | 不变：出图用的那个 deck（主 deck），照片的相机按它解 |
| `others` | 其余的 deck，最多 5 个：`[{"deck": …, "at": [x, y], "turn_deg": t}]` |
| `others[i].deck` | 那个 deck，引擎导出的样子，用它自己的坐标系 |
| `others[i].at` | 它的坐标原点在主 deck 坐标系里的位置，英尺 |
| `others[i].turn_deg` | 它的坐标轴相对主 deck 逆时针转了多少度，可不带（0） |

引擎画的图不用改：离屏出图画的是整个场景，朝向图和三张高视角里本来就有所有 deck。后端跟着变的是四处（`tuning/multideck.py` 和读它的地方）：

1. **靠墙边**（`freestanding.back_edge`）：没贴房子的主 deck 选靠墙边时，避开挨着别的 deck 的边。不避开时，12-30 的两次试跑把第二个 deck 放进了房子里。
2. **画幅**（`widen._key_points`）：扩图的画幅要装下所有 deck。只算主 deck 时朝向图把第二个 deck 切掉一半。
3. **高视角**（`oneshot.view_cameras`）：绕所有 deck 的中点看。
4. **平面图和提示词**（`oneshot.plan_png`、`oneshot.prompt`）：平面图画出每个 deck，写上名字和各自的地板高度（两个且高度不同叫 UPPER DECK / LOWER DECK，其余叫 DECK A、B…）；提示词用单独的文件 `tuning/prompts/deck-build-multi-v3.txt`，列出每个 deck 的尺寸、高度和有没有栏杆，楼梯只在设计里有时才提。只按一个 deck 说明时，模型只建主 deck，把另一个变成一段楼梯（12-30）。记录里 `meta.json` 的 `prompt_version` 是 `deck-build-multi-v3`，多一项 `decks`。

5. **朝向图的相机**（`widen.gentler`，只在有 `others` 时）：deck 伸到离相机很近时，朝向图改从同一视线上更远处画，镜头按同样倍数拉长，再转一下让 deck 的中点留在原处；最远点和最近点到相机的距离比压到 1.8 以内。照片的画幅和扩图不变。原因：解出来的相机离墙 22 ft，两个 16 × 12 ft 的 deck 前后相接伸出 24 ft，朝向图里近的那层是远的那层的几倍大，模型把这个比例照搬了（5 张里 4 张）。在提示词里写明各 deck 的尺寸、要求同一比例（`deck-build-multi-v2`，已删）没有用；改相机后 3 张里 3 张比例正常。记录在 `wall.json` 的 `one_shot.gentler`。

验证到哪一步：离线测试在 arcsite_x 的 `output/deck-ai-multideck-1230/test_multideck.py`（45 项，不调模型）。真模型只跑过一种布局、一张照片：高的 4 ft 带栏杆、矮的 2 ft 接在它外侧；页面里临时往请求里补了 `others` 走通两次（记录 `1230-095723-p2` 是改相机之前，矮的那层明显偏大；`1230-101444-p2` 是之后，再加两次只重跑出图，三张比例都正常）。同一张照片上又各跑了一次另外四种布局（都只有一张图）：矮的接在高的侧面（`1230-103945-p2`）、两个隔开 3 ft（`1230-104242-p2`）、三个（4 ft、2 ft、1 ft，`1230-104629-p2`）、矮的有一半压在高的下面（`1230-104949-p2`），每个 deck 都建出来了，层数、高低、相对位置和平面图一致。叠着的那种，平面图上两个 deck 的名字和边长标注会压在一起，没有改。在房子不同侧的、带楼梯或家具的、别的照片、两步流程，都没有用真模型跑过；两步流程不读 `others`。

## 两步版接口（`app/deck_render.py`）

画布分两步调（接口沿用后端的 analyze / render 两个名字；原来的一步版接口已删，一步版只留在上面的 `tuning.run` 里做实验）：

1. `POST /api/deck/analyze` `{photo, deck}`：photo 是画布准备好的 JPEG（长边 2048、质量 92），deck 是引擎导出的 deck（含 `walls`）。服务端用 Gemini 3.8 Flash 标墙（`camera.mark_wall`，不走 `out/walls.json` 缓存）、检测直线、解相机、沿墙放 deck，返回 `{job, width, height, camera, wall, seconds}`；`camera` 原样传给 `AR_Web_RenderDeckPhotoDiagram`。照片里已有 deck 时，立刻在后台去掉它（`inputs.clean_photo`）。解不出相机 422，Gemini 出错 502（连不上、超时、限流、连接中途被对方掐断、回的不是 JSON 都算：两个模型客户端 `app/gemini.py` 的 `_post`、`tuning/providers.py` 的 `_open` 都换成自己的错误；12-07 之前连接被掐断和回复不是 JSON 没接住，请求以 500 结束）。
2. 画布用这个相机渲两张透明图：只有 deck（隐藏房子和地面），和带地面的（只隐藏房子）。
3. `POST /api/deck/render` `{job, deck_png, ground_png, detail_png?, style, model?, prompt?, retry?}`（p2 流程见下面第 4 条）：去掉埋在地下的部分（`inputs.above_ground`），贴到干净照片上，按 `prompt`（默认 `auto`：看得见 deck 地板用 v10k，否则 v10j；两者分别是 v10c、v10e 加上 `camera.stairs_note` 算出的楼梯位置：楼梯伸出画面时说明它从哪边出画、别处不加楼梯，楼梯都在画面里时与 v10c、v10e 一字不差）让 Gemini 3.1 Flash 出图，按 `check` 打分，最多重试 `retry` 次（默认 2）。返回图、每次的分数、`passed`、`cleaned`。job 30 分钟过期（404）。

每次请求的输入输出存在 `out/live/<时间>-two-step/`（photo、clean、deck/ground 渲染、composite、result、`wall.json`、`meta.json`）。

## 先去 deck、只润色 deck（p2，默认，2026-11-25）

同样两个接口、同样的两张画布截图，服务端流程换成 `pipeline2.py` 的做法（环境变量 `DECK_FLOW=two-step` 换回上面的旧流程）：

1. **检测 + 去 deck 一次调用**（`pipeline2.detect_clean`，Gemini 3.1 Flash Image）：模型先答 DECK / NONE，有就同时出去掉它的图，没有就沿用原图。3 张照片 × 3 次判断全对。模型偶尔答 DECK 却不回图（今天的本地记录 15 次里有 2 次），这时再问一次；还没图，或检测本身失败、说没有而多数标墙说照片里有旧 deck（`existing_deck`，三次里至少两次：单次标墙曾把车库照片门口的台阶标成 deck），就改用 `inputs.clean_photo` 去掉它；也失败就 502，不再带着旧 deck 往下走（那样新 deck 会叠在旧 deck 上，贴回时旧 deck 露在四周）。`wall.json` 的 `detect` 记着问了几次（`tries`）和是谁去掉的（`cleaned_by`）。
2. **墙和相机**：原图上标墙和检测并行；有旧 deck 时，先把去 deck 图对齐到照片的像素上（`pipeline2.register`：模型去 deck 时会把画面平移、缩放，实测最多 56 px、2.5%，在没对齐的图上解出的相机会让 deck 偏离照片里的位置），再在它上面也标墙。每张图同时标 `MARK_READINGS`（3）次，所有放得下 deck 的解里取最一致的一个（`camera.agreed_reading`）：按引擎相机算两两的差别（视点距离除以到 deck 中心的平均距离，加视线夹角和视场角之比），和其余各解差别之和最小的那个；照片里标的墙段没有门、只能按假定的 5 ft 相机高定尺度的解多算 1（`GUESSED_SCALE_COST`）。同一张车库照片单次标墙，墙长 4.4–18.9 ft 不等，19 次里有 5 次尺度错 2–3 倍或选错墙（deck 画得大一倍）；三取一后，用这 19 次的所有三元组模拟，选到坏解的比例从 26% 降到 1.3%；其余 6 张照片每次标墙本就一致，选择不变。回答的 `wall.readings` 是可用的解的个数，`wall.json` 的 `readings` 列出每个解（来源、尺度来源、墙长、相机高、选的墙、`chosen`），`failed_readings` 是没解出、放不下或模型没答上来的。`camera.fit_problems` 拦两种：deck 大半出画；deck 在画面里不到 15% 宽（相机解坏了，如墙长 1514 ft）。拦下的换一次标墙重来，仍不行 422。重来之后一个可用的解都没有、而且每一次都是模型没答上来（连不上、超时、限流、回的不是 JSON 对象）时回 502 `wall analysis: …`：这是模型的失败，可以重试，说明不了照片和 deck；只要有一次是模型答了、照片解不出或放不下，仍是 422（12-07 之前两种都回 422）。deck 比墙宽时不拦，`camera.place` 让它越过墙端（靠左、居中、靠右里画面露出最多的那个）。图纸里 deck 越过它所贴那面墙的端点（绕过房子转角，或伸出房子）超过 1 ft、照片里同一端又是墙角时，以照片为准、对齐这个墙角，不再硬塞进墙里（否则绕过转角的那段会插进房子）；越过墙角的部分在画面外或房子侧面，这时只要 20% 的地板在画面里就放行。deck 贴着两面以上的墙时，照片里的墙是图纸哪一面不再默认是最长那面（`camera.choose_wall`）：每面带墙段的贴墙边都试摆一次，deck 绕过的墙角那一端照片里标出了侧墙（`marks.side_wall`，最长一条线至少 200/1000，短的多是模型把门廊、入户凹进当成侧墙）就加 2 分，最长那面墙默认加 0.5，画面里露出的比例只在分数接近时起作用；选中的边记在摆放结果的 `main_edge`，出图时 deck 用同一个坐标系。照片墙长不作证据（模型常只标房子的一段）。当时的 25 条多墙记录选择都不变。按图纸距离对齐一个看得见的墙角时，只在看得见墙角的那一端把 deck 限制在墙上；另一端若是墙延伸出画面（`cut`），deck 跟着墙伸出画面，同样只要 20% 在画面里（以前会把它往回挪进画面里那段墙，整个 deck 都露出来）。
3. **本地合成**（`pipeline2.compose_images`）：截图切掉地下部分（`inputs.above_ground`，比较“只有 deck”和“deck 在地面上”两张截图：颜色差超过 40 的 deck 像素算被地面盖住；带地面那张是草地的绿、只有 deck 那张不是绿、两张差得看得出来（> 12）的也算；切完再去掉埋掉的部分沿轮廓剩下的细线。后两条 12-07 加：放不下柱子的矮 deck（如 12 in）梁埋在地下，又在 deck 自己的阴影里，和阴影里的草只差 30 多，原来切不掉，贴到照片上像一块板躺在草上，轮廓还留下几条细线——30 组 12 in 的引擎截图里 16 组留着成片的梁，改后 0 组；24–48 in 的 84 组最多多切 714 px，都是埋在地下的部分。地面不是绿草地时（3D 视图的素色外观）第二条不生效，结果和原来一样），贴到底图上，用带地面那张估出 deck 的阴影压暗照片（`shadow_from_ground`，只留和 deck 相连的阴影：地面是草地纹理时，草叶暗处曾被当成几百块阴影），矮 deck 边板下那条缝前面是草时，再让照片自己的草站在缝前面（见下面“缝前的草”），deck 亮度向它周围一圈的照片靠一半（`match_colour`：只调 Lab 的 L，幅度有上限；以前 a/b 也按整张照片拉伸，最多放大 3.3 倍，白栏杆被染成薄荷绿）。
   **缝前的草**（`lawn.in_front`，经 `compose_images(lawn=…)`；开关是 `app/deck_render.py` 的 `LAWN_IN_FRONT`，默认开；12-07 加）：12 in 的 deck 放不下柱子，边板底离地 3.75 in，这条缝贴到照片上是一条笔直的暗带，deck 像悬在草上。院子里这种缝前面本来站着草，所以只改合成这一步的阴影图：缝里离地 2.5 in 以内，阴影换成缝前面那块地面的阴影，顶边跟着照片的草一簇簇起伏、不是一条直线，边板正下方留 0.5 in 阴影。逐列判断、沿落地线平滑（约 2 in 内渐变），两条都成立的地方才盖：（1）矮 deck：deck 高 ≤ 14 in（按 deck 本身的高度，不按截图量：截图上台阶、柱子落在落地线上会让高 deck 看着像矮的），且那一列从落地线到 deck 底的缝 ≤ 6 in；（2）缝前 4 in 的照片颜色是草：色相 46°–150°、饱和度 ≥ 0.25、明度 ≥ 0.12（木头、覆盖物、沥青、石头、水泥、雪都不算，枯黄发褐的草（色相不到 46°）也不算；偏黄的干草地（色相 50°–60°）算，灌木等绿色植物也算，它们同样站在缝前面）。高于 14 in 的 deck 在任何几何计算之前就返回，阴影图逐位不变；算的过程出错时用不带草的阴影图，错误写进返回值的 `lawn` 和 `meta.json` 的 `lawn`，出图不受影响。证据：12-07 三张照片各出 1 次图，同一个模型回答贴回时带不带这张阴影图，边板下那条的亮度从草地的 0.48–0.59 升到 0.72–0.89；114 组存档的引擎图上 36 / 48 in 的 81 组逐位不变（移植后 24–48 in 的 84 组都逐位不变），12 in 的遮盖放行 97.5%。贴回（`beautify_back`）不动：模型并不照着合成图保留那条草，最终图干净靠的是贴回不从模型取形状。没验证的：真正的硬地面照片（只用颜色表和转成灰度的照片离线试过）；每张照片只出过 1 次图。
   底图：没有旧 deck 就是照片本身；有旧 deck 时是 `pipeline2.restore_photo` 拼的——模型去 deck 时整张重画（约 1K 放大，细节只有原图 1/17，还会顺手改花坛、栅栏），所以只在和照片差别大、且挨着旧 deck（原图标墙的 `existing_deck.box`）的那一块用去 deck 图，其余是原照片。要替换的部分超过照片的 `RESTORE_MAX_SHARE`（40%）时，不是去掉了旧 deck，而是模型把房子重画了（检测把门廊、台阶当成 deck：车库照片 51–74%；真的旧 deck 是 5–27%），这时底图就用照片本身，`existing_deck` 报 false，`detect.restored.kept_photo` 写明原因。
4. **deck 原样，整张美化**（`prompts/p2e2.txt` + `pipeline2.beautify_back`，11-30 起默认）：用户觉得出图偏暗，要求"做一下美化，但保持结构、几何、物品不变"。实测暗的来源：模型给 deck 重新打光时把它压暗了（引擎 45–59 → 模型 28–55，满分 100），deck 周围的阴影又整体压了 5–14，而旧融合在 deck 外只取"变暗"。新提示词让模型像专业房产摄影那样把整张修亮、清楚、讨人喜欢，deck 受光明亮、不发灰，阴影柔和自然、带接触阴影，任何东西不改形状和位置。融合仍然不从模型取任何形状：
   - **整张照片**：在离 deck 远的像素上，按 Lab 每个通道拟合一条单调曲线（`grade_curves`，照片 → 模型答回），即模型做的"调色"（曝光、对比、冷暖），套到照片自己的像素上；亮度限在照片的 0.97–1.5 倍，颜色偏移限 ±4。再整体提亮：用 L 的 gamma（不低于 0.75）把平均亮度提高 12/255，暗部提得多、白色不动。原因是模型对黄昏照片几乎不提亮（车库照片 55 进 55 出）。
   - **deck**：合成图的像素，只套同一条亮度曲线和提亮，不套颜色曲线（套了会把白栏杆染成灰绿）；模型的明暗只用来做受光面和背光面，比值限 0.95–1.2，不比引擎更暗；颜色偏移限 ±2。deck 的颜色就是所选风格的颜色。
   - **deck 周围**：调色后的照片在模型更暗的地方压暗（阴影、接触阴影），最深 0.4，且不浅于引擎自己的阴影。
   - **特写参考图**：analyze 多返回一个 `detail` `{camera, width, height}`（`camera.detail_camera`），即从照片的同一个视点转向 deck、收窄视场角，让照片里能看到的那部分 deck 占满一张长边 2048 的图（引擎截图上限就是 2048，所以不能整张放大）。客户端按它再截一张只有 deck 的透明图，以 `detail_png` 传给 render；服务端裁到 deck 加灰底，作为第二张图放进提示词（`[[detail]]…[[/detail]]` 段，没传就去掉），让模型看清 deck 的每个部件。实测两个客户端的特写映射回照片，和照片尺寸的 deck 截图重合度 0.97–0.98，线分辨率是照片里的约 5 倍。最终图里的 deck 像素仍来自照片尺寸的截图。
   - 盲评（6 条记录对 11-30 当时的结果，2 位评审）：综合 10 胜 1 平 1 负，亮度 11 胜，好看 9 胜，照片保真基本持平。前几版的教训：deck 套照片的颜色曲线会染成灰绿；deck 明暗比值放到 1.6，模型会把深色栏杆提成白色（改了材质）。
   p2e1 + `blend_back`（下一条）仍可用 `prompt=p2e1` 调。
   - **引擎按照片的光画 deck**（11-30）：引擎的太阳方向原本固定（`kSunToward`），和照片无关，所以 deck 上的明暗、楼梯上的阴影条可能和照片的光反着来，一看就是贴上去的。标墙时让模型顺带读出照片的光：`light: {sun: left|right|camera|house|camera-left|…|overhead|none, height: low|middle|high, shadows: hard|soft|none}`，三次标墙按多数投票（`camera.voted_light`，同一张照片一次读成从左来、一次读成从右来）。`camera.sun_light` 把它换算成 deck outline 坐标系里朝向太阳的方向（高度 low 20°、middle 40°、high 65°，overhead 或 none 为 80°），再加上相对风格太阳的强度 `sunShare`（hard 1.0、soft 0.8、none 0.6）。analyze 回答里的 `light: {sun, sunShare, …}` 由客户端放进每一张截图的请求，引擎（`AR_Web_RenderDeckPhotoDiagram` 的 `sun`、`sunShare`，`gr3d::CaptureSun`）就在这个太阳下截图，截完恢复 3D 视图自己的光；webar 页面的 three.js 也用同一个方向和强度。引擎截图同时改用 4 倍多重采样抗锯齿，环境光遮蔽用全分辨率高质量（只影响截图，不影响 3D 视图）。盲评（同一套新引擎，开或关照片的光，4 张照片 × 3 位评审）：按当前强度，照片的光大致 10 比 2 胜出，硬光照片胜得最明显。第一版 soft 给 0.45、none 给 0.15，deck 失去明暗和阴影，反而更像剪贴画，那几张输了；改成 0.8 和 0.6 后，原来输的两张 5 比 1 胜回来。光的方向读得不稳，投票只能减轻。
   - **deck 的颗粒和锐度对齐照片**（`beautify_back` 的 `soften`）：引擎的像素太干净、太锐，先把 deck 柔化 0.5 px，再按照片在平坦处的噪声（`photo_grain`，原图实拍约 4/255，修过的图约 0.2）加同样的颗粒。不改任何内容。
   - **试过但没设为默认：用 AI 画的 deck 像素**（`prompts/p2e3.txt` + `pipeline2.ai_deck_back`，`prompt=p2e3` 可调，11-30）。p2e3 让模型把 deck 画得像实拍（真实的板材纹理、柔和的光影和角落遮蔽），并要求每个部件的形状、位置、数量、颜色、材料都不变。`ai_deck_back` 在引擎 deck 上逐块比较模型的答回：去掉细纹理后的明暗图案相关性要够高，低频颜色和明暗要接近；再按引擎渲染的平坦色块把一个面作为整体，多数通过才采用模型的像素，并把大尺度的明暗和颜色锁回引擎的。它能挡住大的改动，比如模型把楼梯挪到中间、多画一张沙发。在同一份答回上和引擎 deck 盲比：真实感明显更好（Flash 12 比 2，Pro 15 比 0），但内容保真 16 票里输 14–15 票，评审指出的有：刷漆的护板变成旧木头、楼梯落脚的平台变成砖、栏杆条并成一块板、椅子木框变色、栏杆断开一截。更窄的采用方式，比如光流对齐、细部件用引擎、限制细节幅度、有界起伏，内容保住了，真实感却没了；光流还会把细栏杆抹成半透明的雾。结论：在"结构几何不变、内容一致"的约束下，用 AI 像素目前做不到既更真实又不改内容。
5. **deck 原样，只融合**（`prompts/p2e1.txt` + `pipeline2.blend_back`，11-29 至 11-30 默认）：引擎渲染的 deck 和上面的热水池、家具、栏杆、楼梯是定稿，模型只负责光线和阴影。答回的图对齐到合成图后：deck 轮廓内用合成图的像素，只叠加模型的明暗（Lab L 的比值，限 0.6–1.5）和颜色（a、b 偏移，限 ±4），两者都只在 deck 内部大尺度模糊，模型画的形状一点不进来；轮廓外只在 deck 周围和引擎阴影一带取模型的"变暗"（阴影、接触阴影），且不浅于引擎自己的阴影；其余是底图。不再按"deck 被改"重试。旧做法（模型重画 deck、再把 deck 一块贴回，`p2l2` + `paste_back`）仍可用 `prompt=p2l2` 调。
   盲评（3 位评委 × 6 张，按"引擎 deck 是定稿"打分，0–5）：新做法 18/18 胜；和引擎一致 4.8 vs 0.6，没加东西 5.0 vs 0.2，照片保持 4.8 vs 1.8，真实感 2.4 vs 2.5。还差：仍有 CG 感（护板、落脚板没质感），柱脚和楼梯脚接触弱。

webar 自己的页面（`static/app.js` 第 5 步 Show in Photo）也走这套：`/api/models` 多返回 `deck`（`app/deck.py` 的 `canvas_deck`，画布导出格式、与 GLB 同一原点；只有一面贴墙的形状不带墙段、在照片的墙上居中，L/U 形带墙段、按绕过的墙角对齐），页面用 three.js 按 `/api/deck/analyze` 的相机把 GLB 画成两张透明图（不画 concrete 立柱基础；带地面那张有阳光阴影），有 `detail` 时再按它画一张只有 deck 的特写（`detail_png`，画不出就不传），再 `/api/deck/render`。风格和画布一样是 5 种（Coastal Escape、Modern Minimalist、English Country Cottage、Scandinavian Hygge、Natural Rustic），按 `arcsite_flutter/appfw_assets/deck_styles/<id>.json` 给 GLB 的各部件上色（板材、踢面、护板 `fascia`、骨架、栏杆柱 `rail_post`、扶手 `rail`、栏杆条 `baluster`；油漆件用它的颜色，木纹件用贴图平均色），同一相机重画；Try Again 重新分析。旧的点墙放 deck 和提示词面板已从页面去掉（服务端旧接口还在）。

页面第 2 步有两个选项（2026-12-07），都随 `/api/models` 发给服务端，不选时和以前一样：
- **Where it stands：Against the house / Freestanding**（`freestanding`）。Freestanding 时没有房子：原来贴房的边也是开放边，四周都有栏杆（这些边没有标签，不放楼梯），导出的 `deck` 里 `house` 为空、不带墙段，于是走下面"没有贴房边的 deck"那三支。
- **Hot tub：None / In a corner**（`hot_tub`）。服务端在 deck 的一个直角外角放一个方形小浴缸（`app/deck.py` 的 `hot_tub_place`）：边长 5 ft，放不下依次试 4.5、4 ft；离栏杆内侧 4 in、离房墙 4 in，让开楼梯口往里 3 ft；几个角都放得下时取离楼梯最远的，一样远取靠房子一侧的，再取靠右的；哪个角都放不下回 422（页面显示原因）。模型里是柜体 `tub_cabinet`、缸沿 `tub_shell`、水面 `tub_water` 三个部件（各风格同色，页面不改它们的颜色），高 32 in；导出的 `deck.furniture` 里是一件 `hot_tub_square`，和画布导出的家具同一格式。页面的平面图在 Review 一步画出浴缸的位置。

旧的照片流程（`/api/models/{id}/photo`）只会把光 deck 贴到墙上，遇到这两种 deck 回 400。

画布截图隐藏房子、地面和立柱基础（基础在地下，顶面与地面齐平切不掉，会被画成混凝土墩）。

盲评（3 位评委，每组 6 张，满分 12/14）：只润色 deck 再贴回 8.8 vs 整张润色 7.1 vs 旧流程 6.0；加对齐和禁止加花后 9.2；去掉墩子后 18 张没有一张露出地下部分（之前 18 张全有），总分 10.0 → 11.3。还没解决：模型仍会在 deck 下加花（约一半），火盆常被换成沙发或花盆。

实验命令：

```sh
.venv/bin/python -m tuning.pipeline2 detect               # 1：检测 + 去 deck，out/p2/detect/
.venv/bin/python -m tuning.pipeline2 wall --repeat 3      # 2：原图和去 deck 图各解几次相机，out/p2/wall/
.venv/bin/python -m tuning.pipeline2 compose              # 3：用 engine/p2/ 的截图合成，out/p2/compose/
.venv/bin/python -m tuning.pipeline2 polish --variants l2 --name d3   # 4：每张照片出 6 次，out/p2/polish/d3/
```

`engine/p2/<照片>.{deck,ground,bare}.png` 是引擎按 `out/p2/cameras.json` 选出的相机截的图（deck：隐藏房子、地面、基础；ground：隐藏房子、基础；bare：只留地面）。每次请求的记录在 `out/live/<时间>-p2/`（多一张 `polished.jpg`：贴回前模型的原图；有旧 deck 时 `clean.jpg` 是模型去 deck 的原图，`base.jpg` 是拼回原照片后的底图，`wall.json` 的 `detect.restored` 记着用了去 deck 图的比例）。

## 没有贴房边的 deck（2026-12-06，p2 流程）

画布发来的 deck 没有任何贴房边（`ledger` 和 `house` 都空：图纸里没画墙，或 deck 离墙超过 12 in）时，以前在调模型之前就回 400（`the deck has no edge against the house`）。现在分三支（`app/deck_render.py` 的 `_free_p2`，规则都在 `tuning/freestanding.py`）：

1. 服务端先选一条“后边线”当作贴房边（`freestanding.back_edge`：台阶对面的那条外边；没有台阶取最长的外边），再把照片读一轮（`prompts/deck-scene-v9.txt`，文字模型，同时读 `SCENE_READINGS` = 3 次）：照片里是什么（`house`：main / edge / other / none）、空地在哪、有没有围栏、光从哪边来。
2. **照片里有能贴 deck 的自家外墙**（多数读数答 `main`）：之后和贴墙画的 deck 完全一样（标墙、解相机、沿墙居中）。墙流程回 422（找不到墙脚线、deck 放不下）时，改回 `CANNOT_ATTACH` 那句给用户看的话。墙流程回 502（标墙时模型一次都没答上来）时原样返回，不说挂不上：12-07 之前这种情况也回 422，用户会被告知换照片或把墙画上，照做也没用。
3. **没有**（`edge` / `other` / `none`）：deck 独立放在空地上，不标墙，也不问图像模型照片里有没有旧 deck。相机：三次读数里至少两次标出了可用的围栏、且彼此接近（中间那次 30‰ 以内有另一次）就用围栏算（围栏当尺子：围栏每一端，视平线在围栏脚上方“相机高 ÷ 围栏高 × 围栏在画面里的高度”处），否则用默认相机（水平、5 ft、63°）。deck 正对相机，后边线朝远处，左右放在空地中间（限制在画面宽度的 35%–65%），远近让前沿占画面宽度的 60%；后边线离围栏脚至少 3 ft、不超出空地远端，前沿（含台阶）不出画面底边；放不下回 422（`NO_OPEN_GROUND`）。出图用 `prompts/p2e2g.txt`：p2e2 改了 3 处措辞，不提房子；“地下部分不画”那句原样保留。

L 形绕墙角（2026-12-09）：贴墙这一支里，轮廓恰好有一个内角的 deck（L 形）不再用后边线贴墙，而是把内角的两条边当作两面房墙（`freestanding.notch_walls`），内角对准照片里房子的墙角，之后走贴墙流程原有的选墙和“绕墙角”摆放（`camera.choose_wall` / `place`）；照片里那一端的墙角在画面外时，按墙在画面里的尽头当墙角。矩形、U 形（两个内角）、内角不是直角（差 15° 以上）、内角边短于 2 ft、内角边上有台阶的，仍用后边线；独立放那一支不变。起因：用户画的 L（29.5 × 23 ft）被把臂的末端贴到墙上，整个 deck 朝镜头伸出 23 ft，看起来和房子是分开的。贴上墙的请求，回答顶层多一项 `bare_edges`（贴墙的每条边 `[[x, y], [x, y]]`，outline 坐标系、英尺），前端原样放进引擎截图请求的 `bareEdges`，引擎在这几段边上不画栏杆；`wall.house_edges` 是这几条边的边号（调试用）。只离线验证过（用 12-09 那次的读数重算摆位），没用真模型出过图。

贴墙画的 deck 不受影响：不读场景，标墙提示词和 p2e2 都没动。这类请求的回答里，`wall` 多了调试用的 `mode`（attached / standalone）、`back_edge`、`house`、`houses`、`scene_seconds`，独立放时还有 `camera_from`、`placed`；记录目录里多一个 `scene.json`（三次读数原文和算出的相机参数）。这类记录里的 `deck.json` 是补上贴房边之后的 deck（多了 `house: [边号]` 和 `back_edge`）。

2026-12-06 用真模型跑过（deck：16 × 12 ft、高 12 in、台阶在边 1，没有贴房边）：只做分析 6 张，4 张没有屋子的走独立放（1 张围栏相机、3 张默认相机），2 张有屋子的挂上墙，每张三次 `house` 读数都一致，没有重试；出图 3 张（独立放 2 张用 `p2e2g`，挂墙 1 张用 `p2e2`），都是第一次就过了管线自己的检查。挂不上（`CANNOT_ATTACH`）和空地放不下（`NO_OPEN_GROUND`）两条报错只离线验过。

还没验证的：围栏办法准不准（见 arcsite_x 的 `output/deck-ai-nohouse-1206/`）；默认相机下 deck 相对院子的大小没有依据。照片是站在高处往下拍的、空地上有树或杂物的，落点会不对。

## 一次出图流程（12-09，`one_shot`）

按请求打开（12-10 起）：`/api/deck/analyze` 带 `one_shot: true` 才走这个流程，这时客户端必须把返回的 `views` 也画出来传给 render，否则 render 回 400。不带这个字段、或带 `false`，走之前的 p2 流程，接口和以前完全一样，所以不会画 `views` 的老客户端不受影响；线上的移植也要按这个默认值来。deck 页面（React，`web/deck-ai-render-v9`）的请求固定带 `true`；webar 自己的页面（`static/app.js`）还没改成新流程，固定带 `false`。服务端设 `DECK_ONE_SHOT=1` 可以让没带字段的请求也走新流程（只用于本地试验）。12-09 到 12-10 之间默认是打开的。

1. **analyze** 在原来的分析之后多两步（`app/deck_render.py` 的 `_one_shot`）：
   - **定画幅**（`tuning/widen.py` 的 `frame`，纯计算）：deck 的地板、栏杆顶、落地轮廓、楼梯加 6% 余量要全部落在画面里。相机不转、不升降、焦距不变；先只加大画幅，deck 有部分落在镜头侧后方时相机沿朝向水平后退（每次 0.5 ft），直到都在镜头前且画幅不超过照片的 1.6 倍。照片本来就装得下时这一步和下一步都跳过。
   - **扩图**（`widen.fill`，`gemini-nano-banana-3`，2K，一次生图）：照片按新相机放进更大的画布（后退时按地面和墙面两个平面投影），灰色部分由模型补，提示词要求照片原样不动、补的景物和照片连续。返回后用特征点核对照片还在原位（缩放差 < 1.5%、转角 < 0.5°、位移 < 画幅宽 0.6%），通过就把照片像素贴回去；不通过重试一次，仍不通过或模型出错就放弃扩图，用原照片继续（`wall.json` 的 `one_shot.not_widened` 记原因）。
   - 返回的 `width`、`height`、`camera` 是引擎要画的那张图：以相机光轴为中心、装得下新画幅的对称画幅，长边不超过 2048（引擎上限，超过时按比例缩小）。服务端收到后自己放大、裁出新画幅。另外多返回 `views`：`[{name, camera, width, height}]`，现在是 `front`、`left`、`right` 三张高视角（绕 deck 中心，以照片相机的方位为基准 0°、±50°，仰角 28°）。不再返回 `detail`。`light`、`bare_edges` 不变。
   - 站在空地上的独立 deck 不扩图（它的相机不是按墙解的），其余相同。
2. **render** `{job, deck_png, views: {front, left, right}, style}`：不需要 `ground_png`、`detail_png`。服务端把 `deck_png` 裁到新画幅、垫浅灰底作为“朝向图”，三张高视角图裁到 deck，再用 deck 数据画一张平面图（`oneshot.plan_png`：选中的贴房边在上、院子在下，带各边尺寸、楼梯、栏杆、家具、房子位置），连同（扩过的）照片一共六张图，一次调用 `gemini-nano-banana-3`（`tuning/oneshot.py`，提示词 `deck-build-v10`）。提示词里朝向图只规定朝向和大致位置，大小和确切位置由模型按平面图尺寸对照照片里的门来定；其余四张只作参考。返回图的尺寸是扩图后的画幅，比原照片大；`widened` 说明有没有扩。缺 `views` 回 400。
3. 和 p2 流程的不同，接入前要知道：deck 是模型画的，不是引擎的像素，细节和大小没有保证；出图那次模型整张重出，照片其余部分不再逐像素保留；墙角在画面外时，分析把照片边缘当墙角，扩图会把墙角画在那里。
4. 记录：`out/live/<时间>-p2/` 里多 `wide.jpg`（扩图结果）、`wide-canvas.jpg`（给模型的画布）、`deck-view.jpg`、`view-*.jpg`、`plan.png`；`meta.json` 的 `flow` 是 `one-shot`。
5. 实验和离线测试在 arcsite_x 的 `output/deck-ai-nohouse-1206/expand-1209/`（`PLAN-v10.md`、`test_one_shot.py`）。六张测试照片各跑过一次；独立 deck、只贴一面墙的普通 deck 没有用这个流程跑过真模型。
6. 提示词的名字（12-10 起，每个提示词是 `tuning/prompts/` 下的同名 `.txt` 文件，文件内容就是发给模型的文字；记录和接口返回里都用这些名字；文字改了就换名字、另存一个文件）：

   | 名字 | 用途 | 模型 | 在哪 | 记在哪 |
   |---|---|---|---|---|
   | `deck-scene-v9` | 读场景：有没有房子、能不能贴墙（只有没画贴房边的 deck 才读） | 文字 | `tuning/prompts/deck-scene-v9.txt` | `scene.json` 的 `prompt_version` |
   | `deck-wall-v9` | 标墙，解相机用 | 文字 | `tuning/prompts/deck-wall-v9.txt`（`camera.WALL_PROMPT` 读它） | `wall.json` 的 `prompts.wall` |
   | `deck-clear-v9` | 判断照片里有没有旧 deck 并去掉 | 生图 | `tuning/prompts/deck-clear-v9.txt`（`pipeline2.DETECT_CLEAN_PROMPT`） | `wall.json` 的 `prompts.clear` |
   | `deck-expand-v9` | 扩图 | 生图 | `tuning/prompts/deck-expand-v9.txt`（`widen.PROMPT`） | `wall.json` 的 `one_shot.prompt_version` |
   | `deck-build-v10` | 一次出图；按贴墙方式有三种措辞，共用这个名字，`meta.json` 的 `prompt_place` 记是哪一种（`corner` / `wall` / `ground`） | 生图 | `tuning/prompts/deck-build-v10.txt`（`oneshot.PROMPT`，其中 `{place}`、`{house_in_plan}` 由 `oneshot.PLACE` 填，三处和栏杆有关的占位由 `oneshot.prompt` 按 deck 有没有栏杆填） | render 返回的 `prompt_version`、`meta.json` |

   p2 流程的 `p2e2`、`p2e2g` 没有改名。
7. **没有栏杆的 deck 不提栏杆**（12-10，`deck-build-v10`）：`deck-build-v9` 的文字不管 deck 有没有栏杆都把“the railing”列为 deck 的一部分，平面图底部固定写着“thick black line = railing”，贴房子的边上还标“no railing”；一个没画栏杆的 L 形 deck（高 2 ft）出图时模型沿外边加了一圈栏杆。现在 deck 没有栏杆时（`oneshot.railed_edges` 为空），提示词去掉这两处“the railing”并加一句这个 deck 没有栏杆、任何边都不要画，平面图不画图例、不标“no railing”；有栏杆的 deck，提示词和平面图与 v9 逐字相同。
