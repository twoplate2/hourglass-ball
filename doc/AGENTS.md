# 跳跳的沙漏 —— 程序架构、实现细节与工程规划（AGENTS.md）

> **用途说明**：本文档供开发 Agent 与工程师在实施、调试与回归时随时查阅，记录已查明的底层根因、技术实现方案、数学物理公式、性能预算及工程红线，防止长上下文工作时遗忘关键约束。产品体验与测试用例以 [DESIGN.md](<DESIGN.md>) 为准，执行进度以 [TASKS.md](<TASKS.md>) 为准。

---

## 一、工作区状态与工程红线（必读）

1. **目录与分支基线**
   - 工作区根目录：`E:\AI_Tools\other\ShaLou`。
   - 根目录当前 `HEAD` 为 `5ba0ef1`（3.47）且带有历史未提交修改；GitHub 最新正式发布版 `3.55` 位于本地分支 `release/3.55-restart-edge`（提交 `1bd8dcf`），其完整检出副本亦见 `temp/2026-11-27_20-24-56_3126185_3.54重新开始排查/repo`。
   - **动工前保护步骤**：开始改源码前，先将当前工作区的 `git diff` 导出备份至 `temp/` 下带时间戳的 `.patch` 文件，并对齐 `3.55` 的重开/状态机修复，再实施本轮重构。
2. **不可触碰的工程红线**
   - **绝对禁止访问 `shalou_temp/`**：不得列举、搜索、索引或读取 `shalou_temp/`，所有 `glob`/`grep` 均指定明确子目录（如 `src/app`、`src/tools`、`doc`）。
   - **临时产物归口**：所有运行日志、探针脚本、截图、录像、备份统一放入 `temp/` 下带时间戳的子目录中。
   - **APK 打包隔离**：在 [buildozer.spec](<../buildozer.spec>) 的 `source.exclude_dirs` 中加入 `doc`（与 `docs,design,_temp,shalou_temp,temp,src/tools` 一并排除），确保开发文档不打入 APK。
   - **杯底初堆高度与体积守恒保护**：保留 [main.py](<../main.py>)、[mound_blend.py](<../src/app/mound_blend.py>) 与 [grain_style.py](<../src/app/grain_style.py>) 中上下球真圆 `Stencil` 裁切、球冠+锥颈体积守恒账本以及首次触底短时间内的杯底积沙高度计算逻辑（`first_pile_height`），不因优化空中沙柱而破坏沙量守恒。

---

## 二、既有版本（v3.19 / v3.47 / v3.55）核心缺陷的底层根因备忘

在重构中必须彻底根除以下已被实测证实的病灶，严禁回退或变相重犯：

1. **点击后卡死 2.2～7.8 秒（“准备中”漫长等待）的根因**
   - `v3.55` 在每局开始时生成随机 64 位 `seed` 传入 `_discharge()`，导致 `@lru_cache` 每局 100% 失效。
   - 后台线程在 `opening_packing.py:settled_section()` 中对 6～9 个圆口切片执行**纯 Python 多重嵌套循环的圆盘滚落接触求交**（1 秒档候选高达 7.3 万次），并在 `_free_flight_map()` 中跑 `120Hz × 513` 网格凸包单调化与直方图池化（桌面单核耗时 0.7～2.34 秒，MuMu 模拟器叠加 Python GIL 争用耗时 **2.19～7.8 秒**）。
2. **运行帧率极低（MuMu 仅 12～24 FPS）的根因**
   - **颗粒数量失控**：`v3.55` 试图靠纯圆盘堆叠填满宽沙柱，导致空中同时存活并绘制的颗粒数膨胀至 **1 秒档 77,216 颗（19 个 Mesh，8.72 MB/帧）、5 秒档 50,678 颗（5.96 MB/帧）、15 秒档 30,016 颗、50 秒档 20,505 颗**（对比流畅版 `v3.19` 仅 1,400～2,800 颗）。
   - **每帧 CPU 插值打包 + 离屏 FBO 超高 Overdraw**：每帧在 CPU 对数万颗粒重算四角顶点与 `np.interp` 沙面高度，并在 `1080×2340` 原生尺寸的离屏 `Fbo` 上执行 20～60 层半透明 `exp()` 片元混合后再二次贴回主画布。
   - **双粒子系统重复运算**：当 `FLOW_RENDERER == "b13"` 时，[main.py](<../main.py>) 的 `update_particles()` 仍在后台用 Python `for` 循环每秒生成最高 ~9,500 颗完全不绘制的“隐形质量载体粒子”。
3. **PC 版画质模糊且锁死 60 FPS 的根因**
   - [main.py](<../main.py>) 在桌面端默认硬编码 `Window.size = (400, 800)`，且未声明 Windows Per-Monitor DPI Awareness，在 1080p 显示器上仅以 `R≈168px` 低分辨率渲染并被系统拉伸。
   - [main.py](<../main.py>) 仅在 Android 环境变量下设置了 `Config.set('graphics', 'maxfps', ...)`，PC 端沿用了 Kivy 默认 `maxfps = 60` 与 SDL2 默认 `vsync = 1`，导致即使 RTX 4070 单帧仅需 1ms 也会被锁在 60 FPS。
4. **沙柱形状在各档位严重失真的根因**
   - **短档水桶腰**：`v3.55` 的 `neck_geometry.py` 将 `MAX_RATIO` 放大至 `0.39`（1 秒档颈宽占球直径 39%）、5 秒档 `0.28`、15 秒档 `0.248`。
   - **重力收束被锁死成直管**：`_stream_x` 的 `narrow` 下限为 `0.87`，`B13Transit.relative_area` 开方后下限为 `0.848`，离开颈口 54px 后彻底变成上下等宽的平行直筒。
   - **档位硬特判造成画风割裂**：1 秒档 `packed_fraction == 1` 且被 `if end == WIDE_PERIOD`（仅等于 5.0 秒生效）漏掉，变成无散粒刀切直木桩；5 秒档跳过了 `front` 首批颗粒横向扩散，首落变成平底方砖；15 秒档孔宽大而出沙率低，单靠离散小圆盘压不住背景，柱芯变成透白筛子。
5. **`v3.56` 录像逐帧复盘查明的四项残留视觉/物理缺陷根因（`v3.57` 重点根除对象）**
   - **开局颈口裂白缝与“透光筛子头”双重缺陷**：
     1. [main.py](<../main.py>) 的 `_falling_front()` 在 `b13` 分支仍叠加了旧模型残留的 `lift = self._sand_neck.opening(age)[2] > 0`，导致开局前 `100ms` 内 `_falling_front() > outlet`，进而使 `overlap = min(..., outlet - _falling_front())` 算出**负值**，`side[-1] = (width, outlet - overlap)` 反而把实心颈底向上拽离出口 `4～8px`，在颈口最窄处生生撕开一道水平白缝！
     2. [b13_stream.py](<../src/app/b13_stream.py>) 的 `_ribbon_profile()` 将前缘渐隐带 `nose_span` 设得过长（`65～95px`），导致开局短沙柱的致密沙芯被整体乘零隐藏，只剩稀疏散点悬在水平硬线下方，且横向破拱时差 `arch_span` 仅 `15～72ms`，呈现“平底喷头筛子团”并在触底前后发生疏密跳变。
   - **初速度“零缓冲弹射”与常规档落底偏快（`< 1.2s`）**：
     `v3.56` 将上球纹理基准常数 `B13_TEXTURE_SPEED = 96.0` 直接当作自由射流初速 $v_0$，并用陡峭幂函数放大短档倍率，导致第 0 毫秒出口速度高达 `107 px/s`（50s 档）至 `511 px/s`（1s 档，末速 `3,193 px/s`），违背静止沙拱由慢到快松脱的人眼直觉；且常规档 `1.16s` 触底节奏偏急促（用户明确要求常规档落底时间 **至少 `2.0 秒`**）。
   - **斜坡滚落“同色隐身”与滑行过短**：
     [short_grain_stream.py](<../src/app/short_grain_stream.py>) 的 `splash_colours()` 对所有 `srest > 0` 的触坡滚动颗粒立即取 `blend = 1.0`，将其色差压死在 `≤ ±6/255`（对比度 `< 2.4%`），在带噪点的沙堆斜坡上完全隐形；同时 `b13` 模式下 `_splash_density *= 0.62` 过度削减了 50s 等常规档飞溅量，`SPLASH_SLIDE_DAMP = 2.1` 阻尼过大导致滚粒滑行不足 `12px` 即停死。
   - **PC 1080p 飞溅颗粒跨 `round()` 阈值暴涨 4 倍且呈无抗锯齿硬方块**：
     1080p 窗口 `_R_inner ≈ 212～224px` 恰好越过 `210px` 临界值，使 `_eject_splash` 中 `round(_R_inner / 140.0)` 从 `1` 阶跃至 `2`（单粒面积暴涨 400%）；且 [flow_splash_experiment.py](<../src/app/flow_splash_experiment.py>) 的片段着色器直接输出纯色轴对齐正方形（`gl_FragColor = frag_color`），在 ~92 PPI 桌面显示器上呈现粗糙刺眼的马赛克方块感。
6. **`v3.57` 全片录像（`D:\Temp\shalou2.mp4`，7,081 帧）逐帧复盘查明的 6 项深层缺陷根因（`v3.58` 重点根除对象）**
   - **P0：Benchmark 结束后正常计时空球底“隔空提前飞溅” 2.23 秒**：
     [frame_benchmark.py](<../src/app/frame_benchmark.py>) 的 `BenchmarkRunner._STATE_FIELDS` 还原了 `_mound_flow_clock = 0.0`，却遗漏了 `_contact_hits`、`_bg_splash_acc`、`_splash_reference_speed`、`_effect_random`、`_splash_stats`，导致 `15s` 轮残留的 `t≈15.0s` 撞击记录留在队列中；而 [main.py](<../main.py>) `_spawn_bg_splashes()` 仅检查 `_mound_flow_clock - hits[0][0] > 0.06`（`0.016 - 15.0 < 0` 永不淘汰），触发空球底持续喷溅。
   - **P0/P1：下落沙柱前锋“秃边齐头香肠棒 + 底部悬空数颗孤点”**：
     [b13_stream.py](<../src/app/b13_stream.py>) 离散粒子外侧车道受 `arch_delay` 与 `1 - 0.14*lane²` 慢速滞后，距尖端上方 `35~60px` 区间尚无外道离散粒到达，但 `_ribbon_profile()` 仍按接近全宽绘制实心条带，直接裸露出无外缘散粒掩护的半透明秃边圆头棒。**正解**：为条带按每个深度 `z` 计算精确物理到达车道包络 $r_{\text{env}}(z, t)$，使条带半径与消融严格落在已抵达离散颗粒包络内部，并在片元径向边界加入微晶粒粗糙扰动，消除秃边与分层感。
   - **P1：末段收尾“一刀平切 + 方形稀疏筛子块滞留 0.5 秒”**：
     [main.py](<../main.py>) `_upper_funnel_params()` 的 `s2 = 1 - smoothstep(0.85, 1.0, p)` 过早将最后 15% 上沙面拉平；[b13_stream.py](<../src/app/b13_stream.py>) 的 `tail_cutoff` 仅 `0.042s` 近乎平切截断且未对末段收窄抽丝，导致断流后宽口慢道残粒悬空成方形筛子云近半秒。**正解**：将上漏斗收平推迟至 `0.97..1.0`，末段采用由外向内的 V 形抽丝收束 `tail_pinch`（外道先止、中轴最后收细落定，条带与离散粒共用同一抽丝宽度包络，同时保持 `test_opening_transit.py` 与 `test_short_grain.py` 全部断流单调性不变量）。
   - **P1：超长档（`3.3h / 16.7h`）触底后僵直干插 `0.30~0.40s` 零飞溅反馈**：
     首批碰撞载体因随机 `lane/jitter` 晚于最快可见先锋粒约 `0.08s`，且细颈初期 `apex < 2.0px` 时 `_eject_impact_churn()` 与 `_eject_slope_roller()` 全被门槛拦截，普通 `_eject_splash` 初期又躲在 `5.6px` 柱宽内部。**正解**：`b13` 首颗载体对准中心先锋车道实现首触毫秒同步；放开 `_eject_impact_churn()` 在低 `apex` 下的冲击缘低掠外溅并承接 `_spawn_bg_splashes` 低堆高槽位，触底即刻呈现细腻微溅。
   - **P2：紧凑竖屏（`_R_inner <= 209px`）斜坡滚落感偏细碎**：
     加强 `_eject_impact_churn()` 上坡贴面低掠滚跳（saltation）与 `_eject_slope_roller()` 初速/长程滑行阻尼（`damp=0.92 / slope_gain=0.86 / rest_life=1.65s`），并适度提高活跃滚落期双极受光反差（停稳仍严格归零 `≤7/255` 无白环）。
   - **P2：所有弹窗打开前 2 帧深灰黑底闪烁**：
     [main.py](<../main.py>) `_SandBgPopup` 将 `_apply_light_theme` 延迟到 `Clock.schedule_once(..., 0)`，导致前 2 帧露出 Kivy 默认深灰容器底板。**正解**：在 `_SandBgPopup.__init__` 构造完毕及 `open()` 内同步立即应用暖白容器背景（幂等去重绑定），实现打开第 0 帧即零闪烁。

---

## 三、核心模块重构设计方案

### 模块 1：PC 1080p 原生高清适配与 120+ FPS 帧率解锁（`main.py`）

1. **Windows 原生高 DPI 感知（import Kivy Window 之前执行）**
   - 在 Windows 平台优先调用 `ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)`（`DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2`），逐级回退 `shcore.SetProcessDpiAwareness(2)` 与 `user32.SetProcessDPIAware()`，确保无论系统缩放是 100% 还是 125%/150%，窗口画布均为 **1:1 物理像素点对点渲染**。
2. **面向 1080p 显示器的自适应默认窗口尺寸**
   - 通过 `SystemParametersInfoW(SPI_GETWORKAREA, ...)` 读取主显示器扣除任务栏后的真实工作区高度 `work_h`（在 `1920×1080` 显示器上通常为 `1032～1040px`）。
   - 未显式传入 `--size` 或 `--landscape` 时，默认竖屏客户区高度取 `clamp(int(work_h - 68), 760, 1440)`（在 1080p 下约为 **`520 × 960`** 原生物理像素，留出标题栏与边框余量，完整落入工作区不溢出），宽高比约 `1 : 1.85`，使玻璃球内径提升至原生高清尺度，同时完整保留 `--size WxH` 与 `--landscape` 命令行兼容。
3. **解锁 PC 帧率上限与 VSync 策略**
   - PC 与 Android 统一在导入 `Window` 前调用 `Config.set('graphics', 'maxfps', _maxfps_knob())`（默认 `"0"`，消除 Kivy `Clock.idle` 的 60Hz 睡眠地板）。
   - 桌面端默认设置 `Config.set('graphics', 'vsync', os.environ.get('HG_VSYNC', '0'))`（支持通过环境变量 `HG_VSYNC=1` 恢复垂直同步）。在本机 `1920×1080 + RTX 4070` 环境下已实测验证 Kivy 空翻转可达 `~660 FPS`，为真实渲染稳定跑在 **180～400+ FPS（远超 120 FPS 要求）** 提供充足余量。

---

### 模块 2：协调瓶颈几何与零等待统一沙流物理模型（`neck_geometry.py`、`grain_style.py`、`b13_stream.py`）

1. **全周期协调瓶颈比例（消除短档水桶腰）**
   - 收回 `0.39 / 0.28` 的夸张开口，建立全档位平滑单调的对数幂插值曲线 `inner_width(period, diameter)`：
     - `1 秒档`：约 **`0.175 * diameter`**（17.5%，宽畅但仍是优雅的沙漏束颈，告别 39% 水桶腰）；
     - `5 秒档`：约 **`0.145 * diameter`**（14.5%，接近经典 15% 黄金比例）；
     - `15 秒档`：约 **`0.120 * diameter`**（12.0%）；
     - `50 秒档`：约 **`0.095 * diameter`**（9.5%，纤细精致且柱芯与边粒层次分明）；
     - `36000 秒（10 小时+）`：平滑收敛至可读下限 **`0.028 * diameter`**（保证至少数像素净通道清晰可见）。
2. **零等待（`< 1 ms`）解析发射与首落流头模型**
   - **彻底移除 `opening_packing.py` 运行时阻塞调用与 `_opening_worker` 线程等待**，`toggle_from_button()` 点击当帧直接启动计时与流沙（启动等待从 `2.2～7.8 秒` 降至 **`0.00 秒`**）。
   - **确定性持久颗粒属性表 `_birth_material()`**：模块加载或首帧一次性缓存固定容量（如 `16,384` 槽位）的颗粒不可变特征 `(offset, radial_r, angle_theta, speed_jitter, radius, tone, drift_seed)`，单局仅用轻量相位偏移改变序列起点，**绝不击穿缓存，也绝不在帧内重抽随机数导致闪烁**。
   - **首落无缝破拱与慢起步 ≥ 2.0s 同重力运动学（`v3.57` 升级，用户已确认方案 A）**：
     - **解耦上球纹理速度与射流初速度（严禁误改 `B13_TEXTURE_SPEED`）**：
       - **陷阱警示**：`B13_TEXTURE_SPEED = 80.0` 被 `main.py`（第 3343、3351、7262 行 `_reservoir_flow_state`）与 `src/tools/test_grain_style.py:389` 用于上球储沙纹理滚动速率归一化，**必须保持为 `80.0` 不变**！
       - 在 `grain_style.py` 中新增独立的射流释放初速 `STREAM_RELEASE_SPEED = 15.0` 与温和视觉重力 `STREAM_GRAVITY = 160.0`（参考球内径 `208.845 px`，满落差 `417.69 px`），专供 `B13Transit.for_glass()` 计算粒子与碰撞载体运动。
     - **分档平滑时间倍率 `time_scale_for_duration(d)`（`d >= 10.0s` 完全同速，`d < 10.0s` $C^1$ 平滑兜底）**：
       - **`d >= 10.0s`（`10s / 15s / 20s / 30s / 50s / 600s / 36000s / 360000s` 全部 100% 完全同速）**：`scale = 1.0`。在 1080p PC 上出口起步初速仅 **`~16.6 px/s`**（前 `100ms` 仅柔和下探 `~2.5px`），首次触底耗时统一为 **`~2.12 秒`（标称 `2.19s`，严格 `≥ 2.0 秒`）**，触底末速约 `~405 px/s`；
       - **`d < 10.0s` 超短档物理防穿帮平滑公式**：令 $u = \frac{10.0 - \max(0.5, d)}{9.0}$，取 $\text{scale}(d) = 1.0 + 1.72 u^2 + 3.25 u^8$（在 $d = 10.0$ 处函数值 `1.0`、一阶导数 `0.0`，严格光滑拼接）：
         - `5.0s` 档：`scale ≈ 1.560`，出口初速 `~26.0 px/s`，首次触底 **`~1.36 秒`**（占周期 27%，消除前 2 秒上杯空掉 40% 的视觉缩水）；
         - `1.0s` 档：`scale ≈ 5.970`，首次触底 **`~0.355 秒`**（满足 `arrival / duration < 0.45`，确保 1 秒 Benchmark 完整覆盖触底飞溅，且最慢外道尾沙在 `1.45s` 前 100% 落定清空）。
     - **根除颈口负重叠白缝与筛子流头**：
       - **白缝修复（[main.py](<../main.py>)）**：第 3452～3458 行 `_falling_front()` 在 `FLOW_RENDERER == "b13"` 分支**去掉旧模型残留的 `lift = self._sand_neck.opening(age)[2]`**（统一从满唇口 `y_end` 零抬升起算），并在第 7041 行强制 `overlap = max(0.0, min(OUTLET_OVERLAP, .4 * (side[0][1] - outlet), outlet - self._falling_front()))`，彻底杜绝开局把实心颈底往上拽出白缝；
       - **饱满圆舌流头修复（[b13_stream.py](<../src/app/b13_stream.py>)）**：
         1. 拉开拱形解锁时差 `arch_span = min(0.22 * end, 0.18 / t_scale)`，令中心 `lane = 0` 最先松脱下垂、贴壁车道平滑滞后跟进；
         2. `_ribbon_profile()` 顶部从 `z_top = -1.8 * grain_scale` 深入颈口内无缝起算，门槛放宽至 `nose_depth > 1.2 * grain_scale` 即刻生效；前缘区域令条带半宽 `radii` 按抛物线圆舌包络自然收拢，并将鼻尖纯颗粒渐隐带 `nose_span` 从 `65～95px` 收紧至 **`max(8.0 * grain_scale, 0.45 * half + 6.0)`（约 `8～14 ref_px`）**；
         3. 将 `_target_grain_rate()` 的最低存活颗粒数下限从 `1100.0` 提升至 **`1600.0`**（仍在单块 `4096` Mesh 容量内），确保 `2.12s` 长落底时间下连 `360000s`（100 小时）极细流在底部 `z=390` 的 `10px` 窗口内颗粒数也稳超 `15` 颗。
3. **统一的重力加速收束（Vena Contracta）与“实芯 + 散边”横向运动**
   - **全档位同一套横向公式，严禁写 `if end == 5.0` 类档位特判**：
   - **主柱收束包络与慢初速解耦**：`stream_core_width_ratio(z)` 采用独立的空间特征收束尺度（`v_contract = 88.0, g_contract = 380.0`），避免因 `STREAM_RELEASE_SPEED` 降低而在颈口下 `5px` 内骤缩掐腰；沙柱离开颈口后在 `50～180px` 内平滑收细至约 `0.64～0.70` 倍口宽。
   - **无拉伸局部颗粒底纹相位**：`CoreRibbonMesh` 的晶粒纵向纹理坐标保持等比例圆粒网格 `pos_z / cell_pitch`，时间推进相位在开局起步期平滑渐入，杜绝颈口底纹高速闪跳或纵向拉丝。
   - **随流微呼吸脉动**：以颗粒出生时间批次 `birth * freq` 生成双侧平滑一维低频噪声，赋予主柱宽度 `±2.5%`、中心轴线 `±1.5%` 的随流下行微起伏（幅度严格受限，绝不形成串珠或蛇形摆动）。
   - **外缘独立散粒剪切剥离**：径向位于外层（$r > 0.72$）的颗粒，在离开颈口约束后获得微小的向外剪切横向速度与个体微扰 $\Delta x_{\text{fringe}}(z)$（随飞行时间以阻尼指数形式展开并受上限约束），在密实收束的柱芯两侧形成自然渐疏、向下飘落的真实边粒层。

---

### 模块 3：120+ FPS 混合渲染管线与零冗余物理步进（渲染与性能核心）

**沙芯与散粒要在两条绘制路径中同时可见。** [b13_stream.py](../src/app/b13_stream.py) 的 `stream_for_renderer()` 按 GPU 渲染器名称选择实现。常规路径 `HybridStream` 用 Mesh 分别绘制沙芯和散粒；Adreno 840 的 `TextureStream` 用 CPU 生成图像，再上传一张 RGBA 纹理。后者源于 3.33 对 Y700 首批落沙闪退的修复（`dec2f2b`）。

3.56（`ce53b90`）引入连续沙芯后，两条路径都收到 `_ribbon_profile()` 产生的 `ribbon_data`。截至 3.58，纹理路径仍只调用 `GrainImage.paint()` 绘制散粒，导致颈口以下整段柱芯透底。原有 Y700 测试核对了单纹理上传、清空和重载；只要还有一粒沙可见，整张纹理就能通过非空断言。

调整沙芯宽度、首尾渐隐、纹理或堆面裁切时，在 PC 隐藏窗口以相同尺寸、沙色、粒度、种子和时刻分别走这两条生产路径，按 TC-04 对照最终画面。保留单纹理上传，并用“只给沙芯、不给散粒”的测试单独核对中心覆盖、堆面裁切和下一次清空，再用正常散粒复查首落与接堆。

**待实现的疏密过渡（TC-04）**。优先调整沙芯外缘与散粒重叠的区域。可从 `sample_grains()` 与 `_ribbon_profile()` 已有的按出生时刻取样逻辑入手：同一侧、同一批离开颈口的沙粒共用一份轻微疏密变化，让该段沙芯的有效宽度、边缘透光程度和附近散粒的分布相互呼应。后续帧按该批沙的下落位置延续变化，左右两侧允许不同步。保留连续柱芯和粒子数量，避免逐帧重新抽样或用整柱宽度同步振荡代替局部变化。

常规 Mesh 路径和 Adreno 840 单纹理路径都要表现这段随流下移的沙簇。先按同种子原速录像复核疏密分界，再判断柱芯纹理速度是否仍需调整；单独调快纹理无法验证这项外观要求。

以下 Mesh 和着色器说明适用于常规绘制路径。

1. **第 1 层：连续光学沙芯条带（`CoreRibbonMesh`，仅 1 个 Mesh、约 48～64 个纵向切片 = ~128 个顶点）**
   - 沿颈口 `outlet` 到当前沙堆顶面 `mound_top` 之间（并精确裁切至首落前缘 `nose_y` 与断流尾缘 `tail_y`），生成一条跟随 $w_{\text{core}}(z)$ 及随流微起伏的竖向三角条带。
   - 片元着色器直接复用预生成细沙颗粒纹理（`packed-grain-*.png`）按真实流束速度向下平铺采样，并施加径向光学消光曲线：中心区域不透明度饱满（彻底杜绝 15 秒/5 秒宽口柱芯透白筛孔），向左右边界 `[0.65 R_jet, 1.0 R_jet]` 平滑衰减至 0，且在首落最前端与断流最末端平滑渐隐，将前/尾端完全交给离散沙粒表现。
   - GPU 开销几乎为零（仅 1 次极小 DrawCall，无离屏 FBO）。
2. **第 2 层：高辨识度持久颗粒层（`GrainSpriteMesh`，全档位严格控制在 `800 ～ 3,200` 颗以内，单块 `4096` 预分配 Mesh）**
   - 由于中心光学底色已由 `CoreRibbonMesh` 托底，离散颗粒不再需要用 5 万～7.7 万颗圆盘去“硬填”实心背景，而是精准分配给：
     - **表层纹理载流颗粒**（分布在柱体各车道，赋予柱芯真实的颗粒跃动肌理）；
     - **两侧剪切剥离边粒**（100% 独立圆盘/短粒图元，清晰表现在浅蓝背景上的外缘散粒）；
     - **首落先锋流头颗粒与末段断流余沙颗粒**（在首尾两端密集采样，保证首落散开与末段收尾完全由真实颗粒构成）。
   - **砍掉全幅离屏 `Fbo` 二次合成**：直接在主画布 `RenderContext` 单 Pass 绘制颗粒图元（每个颗粒带微明暗色调与沙堆表面 `surface_y` 精确片元遮挡裁剪），彻底消除每帧离屏 FBO 清屏、双混合状态切换与数十层 Overdraw。
   - **零分配缓冲区更新**：预分配固定大小的 `np.float32` 顶点数组 `buf`，通过 `memoryview(buf)` 直接赋值给 `mesh.vertices`（实测单次调用 `< 0.01 ms`），运行全程 **零 Mesh 动态扩容、零 Python 列表转换、零大块内存分配**，从根源上消除 GC 引起的 `1% low` 掉帧尖峰。
3. **消除双粒子系统冗余计算（精简 `main.py:update_particles`）**
   - 当启用新沙流渲染管线时，`update_particles()` 不再以每秒 9,500 颗的速率在 Python `for` 循环中生成隐形粒子，而是将碰撞/质量传递代表元的发射率收敛至**物理接触与飞溅所需的精简速率（约 `240 ～ 480 颗/秒`，在途仅 `100 ～ 300 颗`）**，既 100% 精确驱动下杯沙量增长、首触计时与飞溅发射，又将每帧 Python 粒子维护耗时压缩至 **`< 0.15 ms`**。

---

### 模块 4：落点冲击飞溅、长程可见沙坡滚落与 PC 圆形细腻沙粒着色器（`flow_splash_experiment.py`、`short_grain_stream.py`、`splash_motion.py`、`main.py`）

1. **PC 1080p 细腻圆形微立体沙粒合批渲染（解决粗糙方块感）**
   - 在 [flow_splash_experiment.py](<../src/app/flow_splash_experiment.py>) 的 `TINT_VERTEX_SHADER` 与 `FRAGMENT_SHADER` 中保持既有静态顶点表（4 角选择子 `0..3`）、双纹理（`bounds` + `tints`）与 `ColoredSplashBatch` 接口 100% 不变，向片元传递归一化局部坐标 `v_local ∈ [-1, 1]²`：
     - 用圆形距离场 `r = length(v_local)` 裁除四角并做亚像素平滑抗锯齿 `alpha = 1.0 - smoothstep(0.40, 1.0, r)`，彻底把硬边正方形块变成温润圆润的细沙粒；
     - 叠加零均值微切面明暗立体感 `facet = 0.13 * clamp(dot(v_local, vec2(-0.48, 0.68)), -1.0, 1.0)`，既不改变宏观平均亮度（不产生白环），又让每颗飞溅/滚落沙粒具备真实石英砂粒质感。
   - 在 `_draw_splashes()` 中修正 `_R_inner >= 210px` 时因 `_eject_splash` 整数 `round(px)` 跳变至 `2` 带来的粒径翻倍阶跃：按连续目标粒径半径（1080p PC 下有效视觉圆核直径约 `1.2～1.7px`）平滑计算 `draw_scale`，与沙柱外缘细粒尺度严格对齐。
2. **双层冲击飞溅（冲击坑口沸腾簇 + 抛物线外抛散粒）**
   - 移除 `b13` 模式下 `_splash_density *= 0.62` 的过度压制，提升中长周期（如 `50s`）的基础活跃下限，并在 `_spawn_bg_splashes()` 中组合生成：
     - **外抛弹道飞溅粒**（保留经典 `3.3` 抛射契约 `_eject_splash` 签名与 AST 不变）；
     - **冲击圈低空翻腾碎粒与肩部滚落粒**：紧贴锥顶冲击口两侧激起细密低空跃动沙粒，落回坡面后自然衔接到顺坡滚落流。
3. **长程可见沙坡颗粒滚动与滑移（Visible Slope Avalanche）**
   - **滚动期动态受光反差 + 停稳无缝融合**：在 `splash_colours()` 中保持静止/低速落定颗粒与沙堆底色误差 `≤ 7/255`（严格防止堆顶静止白环并通过 `test_splash_colours.py`）；对正在外侧斜坡高速滚动滑移的活跃颗粒（`|svx|` 显著大于静止阈值且 `sstill == 0`），按速度包络赋予自然的亮金/深琥珀双极晶粒闪烁反差（`±18～24/255`），随颗粒减速平滑衰减归零——滚动时肉眼清晰可见，停稳后瞬间无痕融入沙堆。
   - **加长滚落行程**：降低坡面干摩擦阻尼（`SPLASH_SLIDE_DAMP ≈ 1.05`）、增强重力切向加速（`SPLASH_SLOPE_GAIN ≈ 0.78`）、延长滚动寿命上限（`SPLASH_REST_LIFE ≈ 1.40s`）并提高肩部滚粒初速，使滚粒沿圆锥两侧斜坡连续滑落 **`45～110px`** 直达坡腰与坡底。

---

## 四、性能目标预算与验证标准

### 4.1 单帧耗时预算（1080p PC 目标 `< 3.0 ms/帧`，即 `> 300 FPS`，底线 `≥ 120 FPS`）
- 沙流采样 + 顶点向量化填充（`~2,500` 颗颗粒 + `64` 段沙芯）：`< 0.6 ms`
- 精简碰撞载体 + 飞溅与坡面滚落向量化步进（NumPy）：`< 0.3 ms`
- 上下沙体真圆 Stencil + 沙面曲线 + GPU 合批提交 + OpenGL 渲染：`< 1.5 ms`
- **开局启动准备耗时**：**`< 2.0 ms`**（彻底消灭“准备中”等待）
- **1% low 保障机制**：运行期间零临时大数组分配、零纹理重烘、Mesh 预热到位，PC 端 `1% low ≥ 80～100 FPS`，MuMu 模拟器端流畅稳定无卡顿尖峰。

### 4.2 必做实测验证闭环
1. **PC 1080p 实测**：
   - 验证默认窗口在 `1920×1080` 下原生清晰度与尺寸；
   - 运行 1s / 5s / 15s Benchmark，采集真实帧间隔统计（核查平均 FPS ≥ 120、1% low、最慢 5 帧、启动等待 `< 0.05s`）；
   - 抽取 1s / 5s / 15s / 50s 的首落、持续接堆、飞溅滚落、收尾实图逐帧人工复审。
2. **沙柱跨绘制路径的外观复核**：按模块 3 在 PC 隐藏窗口重放。记录实际执行的绘制路径、画面尺寸及计时进度；设备侧结论单独记录。既有模拟器实测见 [TASKS.md](TASKS.md) 的 Phase 5。
3. **对抗性复审**：
   - 对照 [DESIGN.md](<DESIGN.md>) 的 `TC-01 ～ TC-08` 主动挑刺查找反例（如是否有档位边缘过硬、柱芯漏白、飞溅亮圈、PC 飞溅方块马赛克、首落白缝或筛子头、常规档落底不足 2 秒、沙量不守恒或偶发慢帧），发现问题立即修正复测，全部记录在 [TASKS.md](<TASKS.md>) 中。

---

## 五、交接执行防坑清单（供下一位执行模型直接对照落地）

执行模型在动手修改代码与跑 `pre-push` 回归前，务必逐条遵守以下已排明的契约边界：

1. **严禁改动 `_eject_splash` 方法 AST 与 12 个 `SPLASH_*` 基础常量表达式**：
   - `src/tools/test_splash33_impulse.py`（第 131～140 行）会将 `main.py` 中的 `_eject_splash` 方法体及 `SPLASH_SPEED_LO`、`SPLASH_SPEED_HI`、`SPLASH_GAIN`、`SPLASH_ANGLE_MIN`、`SPLASH_ANGLE_MAX`、`SPLASH_HORIZONTAL_ANGLE_LIMIT`、`SPLASH_PX_BASE`、`SPLASH_SIZE_MIX`、`SPLASH_GRAV_LO`、`SPLASH_GRAV_HI`、`SPLASH_LIFT_PX`、`SPLASH_G_SCALE` 与历史基准提交做 **`ast.dump()` 逐字相等校验**！
   - **正确做法**：保持上述函数与 12 个常量原封不动；PC 1080p 粒径细化在 `main.py:_draw_splashes()` 的 `draw_scale` 中完成（注意：`src/tools/test_splash_occlusion.py` 用 `_R_inner = 209.0` 断言 `hw == [0, 1, 1]`，故 `_R_inner <= 209.0` 时须保持 `draw_scale = 1.0`；仅在 `_R_inner > 209.0` 触发了 `round(_R_inner / 140.0) >= 2` 阶跃时将 `draw_scale` 折算至约 `0.58～0.68`，消除 4 倍方块面积暴涨）。
2. **保持 `ColoredSplashBatch` 静态顶点/纹理结构与 `splash_colours` 默认契约兼容**：
   - `src/tools/test_splash_tint_batch.py` 与 `src/tools/verify_splash_tint_paths.py` 会反射加载 `flow_splash_experiment.py` 的顶层常量与类（`CHUNK`、`TEXELS_PER_SPLASH`、`_FLOAT4`、`_FLT`、`TEXEL_STEP`、`TEXEL_STEP_UNIFORM`、`PAD`、`VERTEX_SHADER`、`TINT_VERTEX_SHADER`、`FRAGMENT_SHADER`、`_SELECTORS`、`_INDICES`、`_tint_bytes`、`_tint_context`、`SplashBatch`、`ColoredSplashBatch`、`install`），并校验静态 `mesh.vertices` 不重建、三角面覆盖与 RGBA8 上传字节。圆形抗锯齿与微切面立体光影直接在 `TINT_VERTEX_SHADER`（由 `sel` 计算 `varying vec2 v_local`）+ `FRAGMENT_SHADER` 内完成，且同时兼容桌面 GLSL 与 Android GLES（使用 `$HEADER$`，声明匹配的 `varying`）。
   - `src/tools/test_splash_colours.py` 校验：① 落定颗粒不传额外速度参数时与 `sand_base` 最大色差 `≤ 7/255`；② NumPy 路径与 `numpy=None` 标量路径量化结果逐字节一致；③ `_draw_splashes` 在 `batch` 与 `rect` 两路径传入完全相同的 `colours`。因此 `splash_colours` 新增滚动期动态闪烁反差（如可选关键字 `svxs=None, cx=None, jet_half=None`）时，必须在默认 `svxs=None` 或静止颗粒（`|svx|` 低或 `sstill > 0`）上保持原值不变，且同步实现 NumPy 与纯 Python 标量双分支并在 `_draw_splashes` 统一调用。
3. **随 `≥ 2.0s` 新速度规划需同步更新预期值的单测文件**：
   - `src/tools/test_opening_transit.py`：将 `test_leading_edge_accelerates_smoothly_across_reference_glass` 的 `arrival` 断言从 `1.05 < arrival < 1.35` 更新至新速度区间（如 `2.05 < arrival < 2.35`）；注意保留第 87 行 `periods = (5.0, 5.000001, 6.0, 10.0, 15.0, 20.0, 29.999999, 30.0, 50.0)` 的单调非减与 `30.0 == 50.0` 性质（`d >= 10.0` 恒为 `1.0` 天然满足！）。
   - `src/tools/test_splash33_impulse.py`：将 `test_bulk_front_fits_the_charge_while_splash_speed_stays_comfortable` 中 `1s / 5s / 20s+` 的 `arrivals` 区间更新对齐新规划（`1s` 约 `0.30～0.43s`，`5s` 约 `1.20～1.55s`，`20s/50s/6000s` 均 `> 2.0s` 且互差 `< 0.01s`）。
   - `src/tools/test_short_grain.py`：核验第 109 行 `len(positions(1., 1.45).serial) == 0`（1s 档尾沙在 `1.45s` 前全落定）、第 131 行 `band.sum() > 10`（含 `360000s` 底部密度）及第 138 行 `(1., 2.), (2., 5.), (5., 20.)` 速度递增断言全部通过。
   - `src/tools/test_recorded_flow.py`：若含首触时间区间断言，同步对齐 `≥ 2.0s` 规范。
4. **发布与推送硬性门禁**：
   - 将 `src/app/app_version.py` 的 `APP_VERSION` 从 `"3.56"` 递增为 `"3.57"`；
   - 运行 `.githooks/pre-push` 中的完整 `pyflakes` 静态检查 + 全部 24 个单测脚本 + `check_release_version.py`；
   - 在隐藏 PC 1080p 原生窗口下采集实图做完独立对抗性视觉复审后，以 `3.57 <中文说明>` 格式提交并 `git push origin main`（切勿使用 `git add -A` 把根目录未跟踪探针或临时截图扫入仓库）。

## 收尾的质量与画面核验

以最后可见颗粒接触局部堆面为参照，同时记录每批在途及已落质量、堆顶与两侧坡面的高度、实际绘制轮廓。逐帧检查趋近满量及精确满量两侧的连续性，区分入账延迟、几何反求跳变与绘制切换。保留旧版反例并复核首堆和最终沙量。

3.64 复现确认两项因素叠加。末段的质量颗粒仍以低初速接近满杯，抵达时间晚于多数可见尾沙；旧堆形又把最后一部分空容积集中在杯顶窄带，少量落沙就能推高大片坡面。修复让可见颗粒与质量颗粒共用按出生时刻和颗粒属性确定的末段速度，逐渐提高密集部分的出颈速度，保留少量慢粒。下杯更早向宽圆顶过渡，碰撞和绘制继续按实际已落体积求同一堆面。出口仍按原计时匀量释放。

## 3.66 堆形实现与候选比较

首选在 3.65 的输运与质量入账上单独试验堆形。在侧面仍有净空时保留自然坡度，接近杯壁的肩部连续收拢，最终与既有满杯轮廓相接。对每一候选形状，继续由实际已落体积反求堆高，绘制和碰撞共用表面。先尝试仅调整现有形状混合；单一混合不能兼顾中央与肩部时，再比较按横向位置分别调整的候选。

**审查后的试验顺序。** 分开记录基础坡度衰减与圆顶混合的贡献，保持 3.65 的出沙、粒径和绘制路径作为对照。先在冻结的同一已落量上分别改变一个因素，测左右自由坡、肩部至杯壁净空和堆尖至出口的距离，再挑一项最小改动回到正常计时重放。若需要分区过渡，采用中心至肩部连续、无折角的形状权重，仍使用同一体积反求。指定目标坡面范围后，可用已有环体积权重核算该范围必需的空容积；超过实际剩余容积就缩小目标范围。采样段应标出是否已经贴壁。末段分别记录普通碰撞和堆面上升覆盖颗粒造成的入账，检查是否在一帧内连续抬肩。完全贴近最终轮廓时仍可复用现有形状缓存，避免增加每帧物理或绘制层。

3.66 采用按横向位置连续变化的坡面，影响范围为中轴两侧各 0.64 倍杯半径，与肩部连接处的斜率连续。堆尖偏移在中轴为零；质量反求负责整体高度，绘制与碰撞取同一条曲线。最后 10.5% 的剩余空间逐步收小中央起伏，至剩余 0.6% 回到 3.65 的满杯轮廓并可复用缓存。

## 3.67 落程、堆形与接触时序

3.66 的附加中央起伏会让同一已落体积的反求结果抬高堆顶，继而改变后续接触时刻。3.67 保留自由坡面的原始轮廓，待剩余空间较小时连续并入宽圆顶。末段密集颗粒的出颈加速窗口缩短，使用连续的速度分布；每帧释放的质量批次分布到快慢通道。碰撞、覆盖入账与可见沙面继续使用实际堆形。极短周期提前开始收圆。
