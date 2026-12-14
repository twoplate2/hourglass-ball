"""沙流粒子的向量化物理内核(1.3 / numpy 路线)。

为什么需要它: MuMu 实测 2525 颗粒时 `update_particles` 占 5.79ms(整帧 35%),
每颗粒 ~2.3µs 全是 CPython 字节码 —— **瓶颈不在 GPU**(粒子全关掉帧仍有 8.61ms)。
把粒子全砍光帧也只有 9.7ms, 所以 +200% 必须连物理一起打掉。

⚠️ 逐位等价的三条硬规则(违反任何一条, 画面就会变):

1. **结合律必须照抄**。Python 的 `y += vy*dt + 0.5*g*dt*dt` 等价于
   `y + ((vy*dt) + (((0.5*g)*dt)*dt))`; numpy 里若写成 `py + pvy*pdt + 0.5*g*pdt*pdt`
   会按 `(py + (pvy*pdt)) + (...)` 求值 —— **差一个 ULP**。凡有多项相加, 一律显式加括号。

2. **只算 `[0:n]` 切片**。数组尾部是上一轮的残留值(可能是任意数), 整数组参与运算会
   把垃圾算进去(还可能触发 warning)。

3. **随机数不在这里抽**。命中事件的下标升序返回给调用方, 由调用方按原顺序回放
   `rand() < 0.25` → `rand() < 0.50` → `uniform ×2` → `choice`。

已实测(本机 numpy 2.2.2, 与 CPython 逐位对比): `sin` / 乘加 **0 ULP 差**。

⚠️ **但"`np.power(x, 0.5)` 与 `np.sqrt(x)` 等价"是错的**(2026-10-07 实测纠正)。
本条以前写的是"`x**0.5` / `sqrt` … 全部 0 ULP 差" —— 在 `step` 实际用到的量级
`x ∈ [3600, 7.2e5]` 上, 30 万组里 **166 组(0.055%)差 1 ULP**(相对差 2.2e-16 ≈ eps)。
numpy 的 `power` 走通用 `pow`, 与硬件 `sqrtsd` 的舍入在某些输入上不同。
⇒ **不要为了"看起来更快"把这里的 `np.power(..., 0.5)` 换成 `np.sqrt(...)`** ——
省约 0.03ms, 代价是 0.055% 的粒子每帧挪 1 ULP, 而那正是本项目"逐位等价"的红线。
(要换就先跑 `tools/test_physics_equiv.py` + `tools/inspect_flow.py` 的逐像素。)
"""

import os

import numpy as np

# 🔴 **2026-10-09: 这两个默认值的单一来源。**
#    `main.py` 把 `shrink_ramp` / `shrink_min` **显式**传进 consts(见 `update_particles`
#    附近的 consts dict), 所以生产路径两个数一定一致; 这里只是给**没传键的调用方**
#    (如 `tools/test_physics_equiv.py` 的对照) 一个不会各自漂移的默认。
#    历史: 测试里原来**手抄**了 `40.0` —— 2026-10-09 把 ramp 摊到 200px 时两边立刻分叉,
#    正是这道闸门把它抓红的。
DEFAULT_SHRINK_RAMP = 92.0
DEFAULT_SHRINK_MIN = 0.87


def step(px, py, pvy, pxo, pwp, pwa, psz, pdt, n, c):
    """把 [0:n) 的粒子推进一帧。原地改 py/pvy/px。

    参数
    ----
    px, py, pvy : 每帧变化的字段(会被原地写回)
    pxo, pwp, pwa, psz : spawn 后不变的字段(只读)
    pdt : 本帧步长(只有本帧新生的粒子有偏值, 其余为 dt)
    n   : 存活粒子数
    c   : 常量字典, 见下面 keys()

    返回
    ----
    (hit_idx, peak_offset)
    hit_idx     : 命中(触底)粒子的下标, **升序**, 调用方据此回放随机数与删除
    peak_offset : 更新后的沙堆中心 EMA 偏移
    """
    sl = slice(0, n)
    pxv = px[sl]          # ⚠️ 参数名是 px(不是 x): 用于按 x 查接触高度曲线, 见下
    y = py[sl]
    vy = pvy[sl]
    dt = pdt[sl]

    g = c["g"]
    g_abs = c["g_abs"]
    mound_top = c["mound_top"]
    # 销毁线相对堆面的下移量(见 main.py `KILL_INSET` 的注释)。缺省与标量路径**同源**,
    # 否则 tools/test_physics_equiv.py(它自己建 consts)会量出两条路径不一致。
    ki = float(c.get("kill_inset", os.environ.get("HG_KILL_INSET", "0.0")))

    # ⚠️ 这两个**别名**就够了(原来写的是 `.copy()`, 每帧白拷 2×2750 个 float64 = 44KB):
    #    `y`/`vy` 下面都是**重绑定**(`y = y + ...` / `y = np.where(...)`), 不是原地改;
    #    而 `py[sl]`/`pvy[sl]` 直到函数末尾的 `py[sl] = y` 才被写 ⇒ 在这之前它们就是旧值。
    old_y = y
    old_vy = vy

    # y += vy*dt + 0.5*g*dt*dt —— 括号位置与原式一一对应(见模块头 规则 1)
    b13_motion = c.get("b13_motion")
    if b13_motion is None:
        y = y + (vy * dt + 0.5 * g * dt * dt)
        vy = vy + g * dt
    else:
        y, vy = b13_motion

    # 接触高度按**上一帧的 x** 查 H(x)(专家 dingbu.md §7: 取消平台后不再只认一个 y)。
    # `y <= mound_top` 是必要非充分的免费预筛(锥顶是全堆最高点) ⇒ 只有落到堆附近的才查表。
    # ⚠️ 查找公式必须与 main.py 标量路径**逐位一致**: z<0 → cy[0]; z>=n1 → cy[-1];
    #    其余 i=int(z)(非负 ⇒ 截断), f=z-i, 线性插值。np.clip + minimum 复现同一规则。
    curve = c.get("curve")
    if curve is not None and len(curve[0]) > 1:
        _cx, _cy, _x0, _scale, _n1 = curve
        # 曲线由 main.py 以 Python list 传入(标量路径直接下标读) ⇒ 这里转一次 ndarray
        # 才能做花式索引。129 个 float 的拷贝, 每帧一次, 可忽略。
        _cy = np.asarray(_cy, dtype=np.float64)
        # ★ **只在"够得着沙堆"的那一小撮上查曲线**(2026-10-07 性能)。
        #   原式对**全部 n 颗**都算: `(pxv-_x0)*_scale` / clip / astype(intp) / minimum /
        #   两次 `_cy[...]` **花式索引**(随机访问, ~20ns/元素) / 四五步插值 ——
        #   十来次 n 长度运算, 而每帧真正落到沙面上的只有几十颗。
        #   `hy` 的下游只有两处, 且**都只在 `y <= mound_top` 时读它**:
        #       hit   = (y <= mound_top) & (y <= hy)
        #       hy_eff= np.where(y <= mound_top, hy, mound_top)
        #   ⇒ 先把 `hy` 用 `mound_top` 铺满(这正是"够不着"那批该拿到的值),
        #     子集上算完再散写回去。**逐位不变**: 同一个算式、同一批输入, 一个数都没动。
        near = y <= (c.get("contact_ceiling",mound_top) - ki)
        hy = np.full(n, mound_top) if n else y
        m = np.flatnonzero(near)
        if m.size:
            p = pxv[m]
            z = np.clip((p - _x0) * _scale, 0.0, _n1)
            ii = np.minimum(z.astype(np.intp), _n1 - 1)
            hy[m] = _cy[ii] + (_cy[ii + 1] - _cy[ii]) * (z - ii)
        hit = near & (y <= (hy - ki))
        # ⚠️ 原来这里还有一次 `np.where(y <= mound_top, hy, mound_top)` ——
        #    因为上面已把"够不着"的位置填成 `mound_top` ⇒ 那个 where **恒等于 hy**
        #    (含 NaN: 两边都取 mound_top)。省掉一次 n 长度的 where 与一份临时数组。
        hy_eff = hy
    else:
        hit = y <= (min(mound_top, c.get("contact_ceiling", mound_top)) - ki)
        hy_eff = mound_top
    if hit.any():
        d = old_y - hy_eff
        distance = np.maximum(d, 0.0)          # d if d > 0 else 0
        if b13_motion is None:
            speed = np.maximum(-old_vy, 0.0)
            denom = speed + np.sqrt(speed * speed + 2 * g_abs * distance)
            hit_dt = np.minimum(2 * distance / np.maximum(denom, 1e-6), dt)
            contact_vy = old_vy + g * hit_dt
        else:
            fraction = np.minimum(1., distance / np.maximum(1e-6, old_y - y))
            hit_dt = dt * fraction
            contact_vy = old_vy + (vy - old_vy) * fraction
        y = np.where(hit, hy_eff, y)
        vy = np.where(hit, contact_vy, vy)

    fd = c["gen_y"] - y
    fallen_dist = np.maximum(fd, 0.0)          # fd if fd > 0 else 0

    # 管内填满(shrink=1), 出管后按流量守恒 A·v=常数收缩, 近底 30px 喇叭口微扩
    # ⚠️ 标量版用 `if y > lower_cut: shrink = 1.0` 跳过这一整段; 向量化会对全部粒子求值,
    # 而 lower_cut 以上的粒子 bottom_tube < 0 → 底数可能为负 → power 出 NaN + RuntimeWarning。
    # 底数夹到 1.0 只影响本来就被 np.where 丢弃的那批(y > lower_cut), 在用到的分支上
    # 底数恒 ≥ source_speed_squared(3600), 夹取不改变任何数值。
    below_tube = c["lower_cut"] - y
    # ⚠️ 下限从 `consts` 读(由 main.py 的 `FLOW_SHRINK_MIN` 传入) —— 两条路径**不可能**再各写各的
    _smin = c["shrink_min"]
    # ★ **饱和区短路**(2026-10-07): 标量路径早就这么做了(见 main.py 里 `b_sat` 那段推导),
    #   而这里一直在对**全部**粒子算两次 `np.power` —— 15s 稳态实测 **99.9% 的粒子已在
    #   饱和区**, 那两次 power 全是白算(`np.power` 比逐元素加乘贵一个量级, 实测 n=1560
    #   一次 14µs, 而 `np.sqrt` 只要 1.25µs)。
    #   **逐位不变**: `below_tube >= b_sat + SAT_GUARD` 时原式结果已 ≤ `_smin`、随即被钳到
    #   `_smin`(推导见 main.py 那段); `SAT_GUARD=1px` 的缓冲带把阈值附近的舍入差挡在外面
    #   —— 这条路**标量版已经跑了很久**, 这里只是把同一条搬到向量化侧。
    #   守卫: `tools/test_physics_equiv.py`(标量↔向量化逐位) + 多帧逐像素。
    sat = below_tube >= c["shrink_sat"]
    if sat.all():
        target = np.full(n, _smin)
    else:
        v_at_y = np.power(
            np.maximum(c["source_speed_squared"] + 2 * g_abs * below_tube, 1.0), 0.5)
        target = np.power(c["source_speed"] / v_at_y, 0.5)
        target = np.where(target <= _smin, _smin, target)
        if sat.any():                     # 只把饱和那批覆写成下限(其余原样)
            np.copyto(target, _smin, where=sat)
    RAMP = float(c.get('shrink_ramp', DEFAULT_SHRINK_RAMP))
    shrink_body = np.where(below_tube < RAMP,
                           1.0 + (target - 1.0) * (below_tube / RAMP),
                           target)
    shrink = np.where(y > c["lower_cut"], 1.0, shrink_body)

    cx = c["cx"]
    x = (cx + pxo[sl] * shrink
         + np.sin(fallen_dist * 0.07 + pwp[sl]) * pwa[sl] * (1 - shrink * 0.4))

    # 横向 clamp: 管内壁 / 进下球随球内壁过渡
    dy = y - c["lower_center"]
    r = c["Ri2"] - dy * dy
    raw_ball = np.where(r > 0.0, np.sqrt(np.maximum(r, 0.0)), 0.0)
    t = np.minimum((c["lower_top"] - y) / 30.0, 1.0)
    lim_ball = c["tube_lim"] + (raw_ball - c["tube_lim"]) * t
    lim = np.where(y >= c["lower_top"], c["tube_lim"], lim_ball)
    if 'sprite_pitch' in c:
        from short_grain_stream import sprite_radius
        half_stroke=sprite_radius(c['sprite_pitch'],psz[sl])
    else:
        half_stroke=np.where(psz[sl]>1,psz[sl],.5)
    lim = lim - half_stroke
    lim = np.maximum(lim, 0.0)
    x = cx + np.clip(x - cx, -lim, lim)

    px[sl] = x
    py[sl] = y
    pvy[sl] = vy

    if not hit.any():
        return _EMPTY, _EMPTY, c["peak_offset"]

    # 命中粒子的沙堆中心 EMA —— 顺序必须按下标升序, 与原标量循环一致
    peak_offset = c["peak_offset"]
    if mound_top > c["lower_bot"] + 1:
        # 原标量路径中的静默质量样本不触发落点偏移。
        active = hit if "quiet" not in c else hit & (c["quiet"] == 0.)
        for xv in x[active]:
            peak_offset = peak_offset * 0.97 + (xv - cx) * 0.03
    # hit_dt 必须原样带出去: 调用方要用 `step_dt - hit_dt` 作为 splash 的 _step_dt,
    # 从 post-hit 的 vy 反推会差 ULP。
    return np.nonzero(hit)[0], hit_dt[hit], peak_offset


_EMPTY = np.empty(0, dtype=np.intp)
