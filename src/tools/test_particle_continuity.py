"""真实粒子的出生、飞行和回收检查；不把纹理相位当作粒子身份。

运行单元用例不会启动窗口。隐藏 PC 运行器可调用 snapshot/ContinuityTrace，
在实际 update_particles 前后核对主粒子；不据此声称逐像素或性能验收。
"""
import math
import ast
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import short_grain_stream as renderer


class AdvectedRimTests(unittest.TestCase):
    def test_outlet_edge_groups_remain_visible_during_the_first_aperture(self):
        half = 50.
        birth = np.linspace(3.4, 4.6, 1200, endpoint=False)
        # At this depth v3.28.2's outer grains differ by less than one
        # display pixel even though each grain descends at the right speed.
        y = np.full_like(birth, 300. - .75 * half)
        for side in (-1., 1.):
            x = np.full_like(birth, side * .83 * half)
            kwargs = dict(center=0., outlet=300., half=half, surface=0., source_offsets=x)
            shifted = renderer.advected_edge_positions(x, y, birth, **kwargs) - x
            # Average over 20 ms of neighbouring births to exclude untrackable
            # single-grain jitter. Old and new traces use identical births.
            groups = np.convolve(shifted, np.ones(20) / 20, mode='valid')
            self.assertGreater(np.percentile(groups, 90) - np.percentile(groups, 10), .065 * half)
            self.assertLess(np.max(np.abs(shifted)), .17 * half)
            np.testing.assert_array_equal(
                x, renderer.advected_edge_positions(x, np.full_like(y, 300.), birth, **kwargs))
        core = np.full_like(birth, .20 * half)
        np.testing.assert_array_equal(core, renderer.advected_edge_positions(
            core, y, birth, center=0., outlet=300., half=half, surface=0., source_offsets=core))

    def test_contracted_rim_drifts_without_moving_lip_core_or_contact(self):
        birth = np.arange(256) * .013
        half = 32.
        y = np.full(birth.shape, 160.)
        x = np.full(birth.shape, .70 * half)
        args = dict(center=0., outlet=300., half=half, surface=40.)
        moved = renderer.advected_edge_positions(x, y, birth, **args)
        self.assertGreater(np.ptp(moved), .32 * half)
        np.testing.assert_array_equal(
            moved, renderer.advected_edge_positions(x, y - 8., birth, **args))
        for original, depth in ((x, 300.), (x, 40.), (x * .5, 160.)):
            np.testing.assert_array_equal(
                original, renderer.advected_edge_positions(
                    original, np.full(birth.shape, depth), birth, **args))


def assert_particle_meshes(widget):
    """核对实际上传的顶点和索引，不只相信 renderer 自报的粒子数。"""
    if getattr(widget, 'flow_renderer', None) == 'b13_grains':
        # Each mass carrier represents many visible grains. Inspect the actual
        # optical pass separately from the mass ledger.
        optical = widget._b13_mesh
        if hasattr(optical, 'image'):
            uploaded = np.frombuffer(optical.texture.pixels, dtype=np.uint8)
            if (optical.source_count != widget._short_flow_state['rendered_particles']
                    or not np.array_equal(uploaded, optical.image.rgba.ravel())):
                raise AssertionError('B13 贴图读回与本帧取样或图像不符')
            return optical.source_count
        if not (optical.field.shader.success and optical.context.shader.success):
            raise AssertionError('B13 颗粒累积或着色通道不可用')
        count = 0
        for mesh, _ in optical.batches:
            indices = np.asarray(mesh.indices)
            if not len(indices):
                continue
            n, remainder = divmod(len(indices), 6)
            buffer = np.asarray(mesh.vertices).reshape(-1, 4, 7)
            if (remainder or len(buffer) != optical.chunk or n > len(buffer)
                    or not np.array_equal(indices, optical.indices[:6*n])):
                raise AssertionError('B13 实际绘制的颗粒索引和顶点不匹配')
            vertices = buffer[:n]
            if not np.isfinite(vertices).all() or np.any(vertices[:, :, 4] <= 0):
                raise AssertionError('B13 可见颗粒的位置或大小无效')
            radius = vertices[:, :1, 4:5]
            if not np.allclose(vertices[:, :, 2:4], radius * optical.corners, atol=1e-5):
                raise AssertionError('B13 颗粒的片元坐标和半径不匹配')
            count += n
        if count != widget._short_flow_state['rendered_particles']:
            raise AssertionError('B13 实际上传粒数与当前画面不匹配')
        return count
    counts = widget._particle_counts
    meshes = widget._particle_meshes
    if len(counts) != len(meshes) or sum(counts) != widget.pn:
        raise AssertionError("实际粒子与 Mesh 活跃粒子数不一致")
    order=np.asarray(getattr(widget,'_particle_draw_order',np.arange(widget.pn)),dtype=np.intp)
    if order.shape!=(widget.pn,) or not np.array_equal(np.sort(order),np.arange(widget.pn)):
        raise AssertionError('绘制排序必须是全部真实粒子的完整排列')
    centres = []
    identities = []
    birth_payloads = []
    mode=getattr(widget,'_short_material_mode','carrier')
    if mode not in ('carrier','basic_grains'):
        raise AssertionError('实际Mesh颗粒材质模式不明确')
    carrier=mode=='carrier'
    stride=11 if carrier else 6
    expected_format=[(b'vPosition',2,'float'),(b'vTexCoords0',2,'float'),
                     (b'vTone',1,'float'),(b'vSurface',1,'float')]
    if carrier:expected_format.extend(((b'vBirth',4,'float'),(b'vBirthBlend',1,'float')))
    for mesh, count in zip(meshes, counts):
        fmt=getattr(mesh,'fmt',None)
        if fmt is not None:
            normalized_fmt=[(name.encode() if isinstance(name,str) else name,size,kind)
                            for name,size,kind in fmt]
            if normalized_fmt!=expected_format:
                raise AssertionError('实际Mesh出生材质属性布局不符')
        vertices = np.asarray(mesh.vertices, dtype=np.float32)
        if vertices.size % (4*stride) or not 0 <= count <= vertices.size // (4*stride):
            raise AssertionError("每个粒子必须保留一个完整四边形")
        active = vertices.reshape(-1, 4, stride)[:count]
        if not np.isfinite(active).all():
            raise AssertionError("在途粒子的顶点存在非有限值")
        indices = np.asarray(mesh.indices, dtype=np.int64)[:count * 6]
        if indices.size != count * 6:
            raise AssertionError("在途粒子缺少绘制三角形")
        if count:
            normalized = indices.reshape(count, 6) - np.arange(count)[:, None] * 4
            if not np.all((normalized >= 0) & (normalized <= 3)):
                raise AssertionError("绘制索引指向错误粒子")
            for triangle in (normalized[:, :3], normalized[:, 3:]):
                if np.any(np.diff(np.sort(triangle, axis=1), axis=1) == 0):
                    raise AssertionError("粒子三角形退化，实际不可见")
            if any(not np.all(np.any(normalized == corner, axis=1)) for corner in range(4)):
                raise AssertionError("粒子四边形没有完整绘制")
            centres.append(active[:, :, :2].mean(axis=1))
            identities.append(active[:,:,4])
            if carrier:birth_payloads.append(active[:,:,6:11])
    actual = np.concatenate(centres) if centres else np.empty((0, 2))
    expected = np.column_stack((widget.px[:widget.pn], widget.py[:widget.pn])).copy()
    style=getattr(widget,'_short_flow_state',{}).get('position_style')
    if style is not None:
        if style not in ('depth_only_art_v1','coherent_core_v5','coherent_core_plain_v5',
                         'coherent_core_v6','coherent_core_plain_v6','coherent_core_v10','coherent_core_plain_v10',
                         'coherent_core_v11','coherent_core_plain_v11'):
            raise AssertionError('Unknown particle position style')
        # Independent scalar oracle for the authorized horizontal art offset.
        # Keep strict upload, per-grain identity, vertical position and payload
        # checks. A generic displacement tolerance would hide real regressions.
        pitch=float(widget._short_flow_state['pitch'])
        half=float(widget._taper['t_in'])
        center=float(widget._cx)
        outlet=2*float(widget._neck_y)-float(widget._taper['y_bot'])
        def smooth(a,b,value):
            t=max(0.,min(1.,(value-a)/(b-a)))
            return t*t*(3.-2.*t)
        if half>5*pitch:
            aperture=smooth(5.,8.,half/max(.8,pitch))
            for i,(x,y) in enumerate(expected):
                active=aperture*smooth(1.5*half,8.*half,outlet-y)
                radial=min(1.,abs(x-center)/max(1.,.87*half))
                edge=smooth(.40,.95,radial)
                seed=.5 if style.startswith('coherent_core') else (float(widget.pwp[i])*17.371)%1.
                pull=renderer.ART_STREAM_STRENGTH*active*(.075+.15*edge*seed)
                if active>0.:expected[i,0]=center+(x-center)*(1.-pull)
                if style in ('coherent_core_v5','coherent_core_plain_v5',
                             'coherent_core_v6','coherent_core_plain_v6','coherent_core_v10','coherent_core_plain_v10',
                             'coherent_core_v11','coherent_core_plain_v11'):
                    thin=max(0.,min(1.,(10.-half/max(.8,pitch))/3.))
                    bound=max(pitch,half-1.84*max(.8,pitch))
                    edge_pull=renderer.ART_STREAM_STRENGTH*active*(.075+.075*smooth(.40,.95,bound/max(1.,.87*half)))
                    extent=bound*(1.-edge_pull)
                    u=max(0.,min(1.,abs(expected[i,0]-center)/extent))
                    fill=.45*thin*smooth(.25*half,1.5*half,outlet-y)
                    expected[i,0]=center+(expected[i,0]-center)*(1.+fill*(1.-u*u))
        if style in ('coherent_core_v5','coherent_core_v6','coherent_core_v10','coherent_core_v11'):
            # Independent scalar oracle for the advected material profile.
            for i,(x,y) in enumerate(expected.copy()):
                coordinate=float(widget.pbt[i])*float(widget.pbm[i])*4.
                cell=math.floor(coordinate);t=coordinate-cell;t=t*t*(3.-2.*t)
                side=17.13 if x<center else 63.71
                a=(math.sin(cell*12.9898+side)*43758.5453)%1.
                b=(math.sin((cell+1)*12.9898+side)*43758.5453)%1.
                noise=2.*(a*(1.-t)+b*t)-1.
                if style in ('coherent_core_v6','coherent_core_v10','coherent_core_v11'):
                    other=63.71 if x<center else 17.13
                    a2=(math.sin(cell*12.9898+other)*43758.5453)%1.
                    b2=(math.sin((cell+1)*12.9898+other)*43758.5453)%1.
                    # Equivalent scalar combination, independent of vector code.
                    opposite=2.*(a2*(1.-t)+b2*t)-1.
                    left,right=(noise,opposite) if x<center else (opposite,noise)
                    noise=.70*noise+.30*opposite
                release=smooth(.25*half,1.5*half,outlet-y)
                amount=min(.14 if style=='coherent_core_v5' else .085 if style=='coherent_core_v10' else .10,
                           max(0.,half/max(pitch,.8)-6.)*.04)
                expected[i,0]=center+(x-center)*(1.+amount*release*noise)
                if style=='coherent_core_v10':
                    expected[i,0]=(center+(x-center)*(1.+amount*release*(left+right)*.5)
                                   +.20*half*amount*release*(right-left))
                    blend=smooth(.100,.103,half/max(float(widget._R_inner),1e-6))
                    old_amount=min(.14,max(0.,half/max(pitch,.8)-6.)*.04)
                    old=center+(x-center)*(1.+old_amount*release*(left if x<center else right))
                    expected[i,0]=old+(expected[i,0]-old)*blend
                if style=='coherent_core_v11':
                    available=max(0.,half/max(pitch,.8)-6.)*.04
                    inflation=smooth(.100,.103,half/max(float(widget._R_inner),1e-6))
                    expected[i,0]=(center+(x-center)*(1.+min(.0125,available)*inflation*release*(left+right)*.5)
                                   +half*min(.034,.40*available)*release*(right-left)*.5)
    if style=='coherent_core_v11' and widget.pn:
        from short_grain_stream import advected_edge_positions
        expected[:,0]=advected_edge_positions(expected[:,0],expected[:,1],widget.pbt[:widget.pn],
            center=center,outlet=outlet,half=half,surface=widget.get_mound_top_y(),
            source_offsets=widget.pxo[:widget.pn])
    tail_style=getattr(widget,'_short_flow_state',{}).get('tail_style')
    if tail_style is not None:
        if tail_style not in ('exposed_grain_cap_v1','exposed_grain_cap_v2'):
            raise AssertionError('Unknown drained-stream style')
        min_count=2 if tail_style=='exposed_grain_cap_v1' else 1
        if widget.pn>=min_count and getattr(widget,'_sand_released',0.)>=1.-1e-12:
            top=max(expected[:,1]);bottom=min(expected[:,1])
            gap=max(0.,outlet-top)
            amplitude=min(.60*half,2.5*gap)
            if tail_style=='exposed_grain_cap_v1':
                amplitude=min(.30*half,3.*pitch,1.25*gap,.35*(top-bottom))
            if amplitude>0.:
                for i,(x,y) in enumerate(expected):
                    d=max(0.,min(1.,(top-y)/(2.5*amplitude)))
                    cap=1.-d*d*(3.-2.*d)
                    radius=min(1.,abs(x-center)/max(1.,half))
                    expected[i,1]=y-amplitude*cap*(.15+.85*radius*radius)
    if style=='coherent_core_v11' and widget.pn:
        from short_grain_stream import rounded_front_positions
        expected[:,1]=rounded_front_positions(expected[:,0],expected[:,1],center=center,
            outlet=outlet,half=half,surface=widget.get_mound_top_y(),pitch=pitch)
    expected=expected[order]
    if actual.shape != expected.shape or not np.allclose(actual, expected, rtol=0, atol=2e-4):
        raise AssertionError("实际 Mesh 没有逐颗跟随真实粒子坐标")
    if widget.pn:
        codes=(((np.asarray(widget.pwp[:widget.pn])/math.tau)%1.)*.5
               +(np.asarray(widget.psz[:widget.pn])>1))[order]
        if not np.allclose(np.concatenate(identities),codes[:,None],rtol=0,atol=2e-7):
            raise AssertionError('实际Mesh粒子seed或粒径身份不符')
    if widget.pn and carrier:
        # Independently calculate the upload contract; do not compare the
        # payload helper with itself or trust a renderer-reported count.
        times=np.asarray(widget.pbt[:widget.pn],dtype=float)[order]
        scales=np.asarray(widget.pbm[:widget.pn],dtype=float)[order]
        x=widget._cx+np.asarray(widget.pxo[:widget.pn],dtype=float)[order]
        blend=np.clip(times/.3,0.,1.);blend=blend*blend*(3.-2.*blend)
        jump_y=float(widget._short_flow_context['sand_jump_y'])
        try:pin=float(widget._short_flow_context['sand_mix_pin'])
        except (KeyError,TypeError):pin=-1.
        if pin>=0.:blend[:]=pin
        payload=np.column_stack((x,(times*scales)%16.,(times*.125)%1.,
                                 (times*.0625*jump_y)%1.,blend)).astype(np.float32)
        if not np.allclose(np.concatenate(birth_payloads),payload[:,None,:],rtol=0,atol=2e-5):
            raise AssertionError('实际Mesh出生材质参数未随同一粒子保留')
    return len(actual)


def snapshot(widget):
    """pwp/ptl 出生后不变；落地压紧数组时，下标不再是同一粒子。"""
    rows = {}
    appearance={}
    birth_material={}
    for i in range(widget.pn):
        key = (float(widget.pwp[i]), float(widget.ptl[i]))
        if key in rows:
            raise AssertionError("同帧粒子身份重复，无法据此追踪")
        rows[key] = (float(widget.px[i]), float(widget.py[i]),
                     float(widget.pvy[i]))
        appearance[key]=(float(widget.pxo[i]),float(widget.pwa[i]),int(widget.psz[i]))
        birth_material[key]=(float(widget.pbt[i]),float(widget.pbm[i]))
    cx, cy, x0, scale, n1 = widget._mound_contact_curve()
    app = sys.modules[widget.__class__.__module__]
    b13 = None
    outlet = float(2 * widget._neck_y - widget._taper["y_bot"])
    launch_y = outlet
    neck = getattr(widget, '_sand_neck', None)
    if app.FLOW_RENDERER == 'b13':
        b13 = (widget.elapsed + widget._stream_settle_age, widget._b13_transit)
        if neck is not None:
            launch_y += neck.opening(b13[0])[2]
    return {
        "particles": rows,
        "curve": (list(cx), list(cy)),
        "top": float(widget.get_mound_top_y()),
        "outlet": outlet,
        "neck": neck,
        "scale": float(widget._particle_motion_scale),
        "tube_height": float(widget._tube_h),
        "aperture_half":float(widget._taper['t_in']),
        "appearance":appearance,
        "birth_material":birth_material,
        "b13":b13,
        "motion":dict(cx=widget._cx,cut=outlet,launch_y=launch_y,
            top=widget._lower_sand_top,center=widget._lower_y_c,radius=widget._R_inner,
            coarse_width=hasattr(widget, '_coarse_width_parameters') and app._TWOIMPL >= 3,
            half=widget._taper['t_in'],pitch=renderer.stream_pitch(widget._R_inner,
                app.SAND_MATERIAL_COARSE,widget._taper['t_in'])),
    }


def _surface(state, x):
    xs, ys = state["curve"]
    if len(xs) < 2:
        return state["top"]
    if x <= xs[0]:
        return ys[0]
    if x >= xs[-1]:
        return ys[-1]
    # 查表的横坐标等距，与主粒子的接触查表一致。
    z = (x - xs[0]) * (len(xs) - 1) / (xs[-1] - xs[0])
    i = min(int(z), len(xs) - 2)
    return ys[i] + (ys[i + 1] - ys[i]) * (z - i)


def _predicted_x(before, key, predicted, gravity):
    m=before['motion'];off,amp,size=before['appearance'][key]
    depth=max(0,m['cut']-predicted)
    speed=60*before['scale']
    target=max(.87,math.sqrt(speed/math.sqrt(speed*speed+2*abs(gravity)*depth)))
    ramp=92.
    if m.get('coarse_width'):
        diameter=max(1.,2.*m['half'])
        lower=min(.87,max(.38,3.3*m['pitch']/max(1.,m['half'])))
        target=max(lower,(1.+depth/(2.25*diameter))**-.25)
        ramp=min(ramp,.55*diameter)
    shrink=1 if predicted>m['cut'] else 1+(target-1)*min(1,depth/ramp)
    fallen=max(0,m.get('launch_y',m['cut'])-predicted)
    raw=off*shrink+math.sin(fallen*.07+key[0])*amp*(1-shrink*.4)
    lim=m['half']
    if predicted<m['top']:
        ball=math.sqrt(max(0,m['radius']**2-(predicted-m['center'])**2))
        lim+=(ball-lim)*min(1,(m['top']-predicted)/30)
    lim=max(0,lim-renderer.sprite_radius(m['pitch'],size))
    return m['cx']+max(-lim,min(lim,raw))


class ContinuityTrace:
    """只接受积分可达堆面的回收，不允许半空消失后重用旧身份。"""
    def __init__(self):
        self.retired = set()
        self.births = self.contacts = self.survivor_steps = 0

    def observe(self, before, after, dt, spread_ratio=0.0, kill_inset=0.0):
        previous, current = before["particles"], after["particles"]
        if dt < 0 or not math.isfinite(dt):
            raise AssertionError("无效步长")
        if dt == 0 and previous != current:
            raise AssertionError("暂停时粒子的身份或位置不连续")
        gravity = -450.0 * before["scale"] ** 2
        tolerance = 2e-5
        b13 = after.get('b13')
        if b13 is not None:
            from grain_style import B13_REFERENCE_RADIUS
            clock, transit = b13
            glass_scale = after['motion']['radius'] / B13_REFERENCE_RADIUS
            launch_y = after['motion']['launch_y']
            previous_launch_y = before['outlet']
            if before['neck'] is not None:
                previous_launch_y += before['neck'].opening(max(0., clock-dt))[2]
        for key, (x, y, vy) in previous.items():
            if b13 is None:
                predicted = y + vy * dt + 0.5 * gravity * dt * dt
                speed_y = vy + gravity * dt
            else:
                birth = before['birth_material'][key][0]
                release = {"birth": birth} if getattr(transit, "slip_spread", 0.) else {}
                age = clock - birth
                lane = before['appearance'][key][0] / before['aperture_half']
                factor = transit.lane_factor(lane, key[0] / math.pi - 1., **release)
                start = transit.age_at((previous_launch_y - y) / glass_scale) / factor
                if abs(age - dt - start) > tolerance:
                    raise AssertionError("同一批过口沙的飞行时钟不连续")
                predicted, speed_y = transit.motion(age, lane, key[0] / math.pi - 1.,
                                                     launch_y, glass_scale, **release)
            if key in current:
                if 'birth_material' in before:
                    if after.get('birth_material',{}).get(key)!=before['birth_material'][key]:
                        raise AssertionError('同一粒子的出生材质身份突变')
                if abs(current[key][0]-x)>1.0+dt*(abs(vy)+abs(gravity*dt)):
                    raise AssertionError("同一粒子的横向位置突变")
                if 'motion' in before:
                    if after['appearance'][key]!=before['appearance'][key]:
                        raise AssertionError('同一粒子的粒径或运动身份突变')
                    expected = _predicted_x(before, key, predicted, gravity)
                    if abs(current[key][0]-expected)>tolerance:
                        raise AssertionError('同一粒子的横向轨迹不连续')
                if abs(current[key][1] - predicted) > tolerance:
                    raise AssertionError("同一粒子的下落位置不连续")
                if abs(current[key][2] - speed_y) > tolerance:
                    raise AssertionError("同一粒子的速度不连续")
                self.survivor_steps += 1
            else:
                contact = _surface(before, x) - kill_inset
                if b13 is not None:
                    next_x = _predicted_x(before, key, predicted, gravity)
                    contact = max(contact, _surface(after, next_x) - kill_inset)
                if predicted > contact + tolerance:
                    raise AssertionError("粒子尚未触及堆面便消失")
                self.retired.add(key)
                self.contacts += 1
        births = current.keys() - previous.keys()
        if births & self.retired:
            raise AssertionError("已回收的粒子身份在半空复活")
        outlet = before["outlet"]
        lowest = (outlet - max(0.0, spread_ratio) * before["tube_height"]
                  - 60.0 * before["scale"] * dt + 0.5 * gravity * dt * dt)
        for key in births:
            y = current[key][1]
            half=before.get('aperture_half',float('inf'))
            center=before.get('motion',{}).get('cx',0.0)
            radius=0.0
            if 'motion' in before and key in after.get('appearance',{}):
                radius=renderer.sprite_radius(before['motion']['pitch'],after['appearance'][key][2])
            if abs(current[key][0]-center)+radius>half+tolerance:
                raise AssertionError('新粒子的横向出生位置越过出口')
            if b13 is not None:
                birth = after['birth_material'][key][0]
                release = {"birth": birth} if getattr(transit, "slip_spread", 0.) else {}
                lane = after['appearance'][key][0] / half
                expected, _ = transit.motion(clock - birth, lane, key[0] / math.pi - 1.,
                                             launch_y, glass_scale, **release)
                if not -tolerance <= clock - birth <= dt + tolerance or abs(y - expected) > tolerance:
                    raise AssertionError("新粒子没有沿杯口的速度出生")
            elif not lowest - tolerance <= y <= outlet + tolerance:
                raise AssertionError("新粒子并非从出口出生")
        self.births += len(births)


def _state(rows, surface=0.0):
    return dict(particles=dict(rows), curve=([], []), top=surface,
                outlet=100.0, scale=1.0, tube_height=5.0)


class ContinuityTraceTests(unittest.TestCase):
    def test_birth_footprint_outside_aperture_fails(self):
        key=(.1,.02);before=_state([]);before.update(aperture_half=10,motion=dict(cx=0,pitch=1))
        after=_state([(key,(9,99.7,-45))]);after['appearance']={key:(9,.5,2)}
        with self.assertRaisesRegex(AssertionError,'横向出生'):
            ContinuityTrace().observe(before,after,.01)

    def test_birth_outside_aperture_fails(self):
        before=_state([]);before['aperture_half']=10
        after=_state([((.1,.02),(1000,99.7,-45))])
        with self.assertRaisesRegex(AssertionError,'横向出生'):
            ContinuityTrace().observe(before,after,.01)

    def test_horizontal_teleport_fails(self):
        before=_state([((.1,.02),(0,50,-20))])
        after=_state([((.1,.02),(1000,49.7775,-24.5))])
        with self.assertRaisesRegex(AssertionError,"横向"):
            ContinuityTrace().observe(before,after,.01)

    def test_compaction_does_not_change_identity(self):
        a, b = (0.11, 0.021), (0.22, 0.022)
        before = _state([(a, (0, 0.1, -20)), (b, (1, 50, -20))])
        after = _state([(b, (1, 49.7775, -24.5))])
        trace = ContinuityTrace()
        trace.observe(before, after, .01)
        self.assertEqual((trace.contacts, trace.survivor_steps), (1, 1))

    def test_birth_material_identity_survives_compaction_and_pause(self):
        a,b=(.11,.021),(.22,.022)
        before=_state([(a,(0,.1,-20)),(b,(1,50,-20))])
        before['birth_material']={a:(.05,1.),b:(1.25,2.)}
        after=_state([(b,(1,49.7775,-24.5))])
        after['birth_material']={b:(1.25,2.)}
        ContinuityTrace().observe(before,after,.01)
        ContinuityTrace().observe(after,after,0)
        changed=dict(after,birth_material={b:(1.26,2.)})
        with self.assertRaisesRegex(AssertionError,'出生材质身份'):
            ContinuityTrace().observe(after,changed,0)

    def test_airborne_removal_fails(self):
        before = _state([((.1, .02), (0, 50, -20))])
        with self.assertRaisesRegex(AssertionError, "尚未触及"):
            ContinuityTrace().observe(before, _state([]), .01)


    def test_new_particle_in_middle_fails(self):
        after = _state([((.1, .02), (0, 50, -20))])
        with self.assertRaisesRegex(AssertionError, "出口出生"):
            ContinuityTrace().observe(_state([]), after, .01)

    def test_outlet_birth_with_partial_step_is_valid(self):
        after = _state([((.1, .02), (0, 99.7, -45))])
        trace = ContinuityTrace()
        trace.observe(_state([]), after, .01)
        self.assertEqual(trace.births, 1)

    def test_pause_keeps_the_same_particle(self):
        state = _state([((.1, .02), (0, 50, -20))])
        ContinuityTrace().observe(state, state, 0)
        moved = _state([((.1, .02), (0, 49, -20))])
        with self.assertRaisesRegex(AssertionError, "位置不连续"):
            ContinuityTrace().observe(state, moved, 0)

    def test_retired_identity_cannot_reappear(self):
        key = (.1, .02)
        trace = ContinuityTrace()
        trace.observe(_state([(key, (0, 0.1, -20))]), _state([]), .01)
        with self.assertRaisesRegex(AssertionError, "复活"):
            trace.observe(_state([]), _state([(key, (0, 99.7, -45))]), .01)

    def test_contact_uses_local_surface(self):
        before = _state([((.1, .02), (-1, 2.0, -20))], surface=10)
        before["curve"] = ([-1, 0, 1], [0, 10, 0])
        with self.assertRaisesRegex(AssertionError, "尚未触及"):
            ContinuityTrace().observe(before, _state([]), .01)


class ParticleVertexTests(unittest.TestCase):
    def pack(self, xs, ys, phases, sizes, pitch=1.7):
        self.assertTrue(hasattr(renderer, "particle_vertices"),
                        "旧整柱纹理没有逐颗粒子的真实顶点，不能通过连续身份契约")
        return renderer.particle_vertices(xs, ys, phases, sizes, pitch)

    def test_every_live_particle_has_its_own_short_quad(self):
        xs, ys = [0.0, 2.0, -7.0], [100.0, 52.5, 1.0]
        vertices = self.pack(xs, ys, [.1, 1.2, 5.7], [1, 2, 1])
        self.assertEqual(vertices.shape, (3, 4, 5))
        self.assertEqual(vertices.dtype, np.float32)
        self.assertTrue(np.isfinite(vertices).all())
        np.testing.assert_allclose(vertices[:, :, :2].mean(axis=1),
                                   np.column_stack((xs, ys)), rtol=0, atol=2e-5)
        spans = np.ptp(vertices[:, :, :2], axis=1)
        self.assertTrue((spans > 0).all())
        self.assertTrue((spans[:, 1] <= 3.0 * spans[:, 0]).all(),
                        "短粒不能重新拉成长条")
        uv = vertices[:, :, 2:4]
        self.assertTrue((np.abs(uv) <= 1.0).all())
        self.assertTrue((np.ptp(uv, axis=1) > 0).all())

    def test_identity_survives_compaction_and_position_change(self):
        first = self.pack([1, 2, 3], [90, 80, 70], [.2, .4, .6], [1, 2, 1])
        second = self.pack([2.1, 3.1], [75, 65], [.4, .6], [2, 1])
        np.testing.assert_array_equal(first[1:, :, 2:], second[:, :, 2:])
        np.testing.assert_allclose(second[:, :, :2].mean(axis=1),
                                   [[2.1, 75], [3.1, 65]], rtol=0, atol=2e-5)

    def test_single_particle_cannot_be_sieved_away(self):
        for phase in np.linspace(0, math.tau, 31):
            for depth in (99.5, 55, .5):
                result = self.pack([10], [depth], [phase], [1])
                self.assertEqual(result.shape, (1, 4, 5))

    def test_empty_input_produces_no_phantom_grain(self):
        result = self.pack([], [], [], [])
        self.assertEqual(result.shape, (0, 4, 5))

    def test_repeated_render_does_not_move_or_recolour_paused_grains(self):
        args = ([1, 2], [90, 30], [.2, .4], [1, 2])
        np.testing.assert_array_equal(self.pack(*args), self.pack(*args))


class ParticleMeshUploadTests(unittest.TestCase):
    def fixture(self):
        w=types.SimpleNamespace(pn=2,_cx=20.,px=np.asarray([1.,2.]),
            py=np.asarray([90.,60.]),pwp=np.asarray([.2,.4]),psz=np.asarray([1,2]),
            pxo=np.asarray([-3.,4.]),pbt=np.asarray([.05,1.25]),pbm=np.asarray([1.,2.]),
            _short_flow_context={'sand_jump_y':1.6})
        # Build an independent reference payload, not the production helper.
        b=np.clip(w.pbt/.3,0,1);b=b*b*(3-2*b)
        payload=np.column_stack((w._cx+w.pxo,(w.pbt*w.pbm)%16,
            (w.pbt*.125)%1,(w.pbt*.1)%1,b))
        v=np.zeros((2,4,11),dtype=np.float32)
        v[:,:,:5]=renderer.particle_vertices(w.px,w.py,w.pwp,w.psz,1.7)
        v[:,:,6:]=payload[:,None,:]
        fmt=[(b'vPosition',2,'float'),(b'vTexCoords0',2,'float'),
             (b'vTone',1,'float'),(b'vSurface',1,'float'),
             (b'vBirth',4,'float'),(b'vBirthBlend',1,'float')]
        mesh=types.SimpleNamespace(vertices=v.ravel(),fmt=fmt,
            indices=[0,1,2,2,3,0,4,5,6,6,7,4])
        w._particle_meshes=[mesh];w._particle_counts=[2]
        return w,v

    def test_exact_eleven_float_upload_matches_actual_identity_and_birth(self):
        w,_=self.fixture()
        self.assertEqual(assert_particle_meshes(w),2)

    def test_current_clock_replacing_frozen_birth_is_rejected(self):
        w,v=self.fixture();v[:,:,7]=7.5
        with self.assertRaisesRegex(AssertionError,'出生材质参数'):
            assert_particle_meshes(w)

    def test_diagnostic_mix_pin_is_checked_instead_of_birth_blend(self):
        for pin in (0.,.25,1.):
            with self.subTest(pin=pin):
                w,v=self.fixture();w._short_flow_context['sand_mix_pin']=pin
                v[:,:,10]=pin
                self.assertEqual(assert_particle_meshes(w),2)
                v[0,:,10]=pin+.125
                with self.assertRaisesRegex(AssertionError,'出生材质参数'):
                    assert_particle_meshes(w)

    def test_seed_swap_is_rejected_even_when_positions_are_correct(self):
        w,v=self.fixture();v[:,:,4]=v[::-1,:,4].copy()
        with self.assertRaisesRegex(AssertionError,'seed或粒径身份'):
            assert_particle_meshes(w)

    def test_carrier_layout_and_position_checks_cannot_be_bypassed(self):
        w,v=self.fixture();w._particle_meshes[0].fmt[-2]=(b'vBirth',3,'float')
        with self.assertRaisesRegex(AssertionError,'属性布局'):
            assert_particle_meshes(w)
        w,v=self.fixture();v[0,:,0]+=10
        with self.assertRaisesRegex(AssertionError,'真实粒子坐标'):
            assert_particle_meshes(w)
        w,v=self.fixture();w._particle_meshes[0].vertices=v[:,:,:6].ravel()
        with self.assertRaisesRegex(AssertionError,'完整四边形'):
            assert_particle_meshes(w)


class BirthStorageTests(unittest.TestCase):
    def storage(self,numpy_backend):
        root=Path(__file__).resolve().parents[2]
        tree=ast.parse((root/'main.py').read_text(encoding='utf-8'))
        fields=next(ast.literal_eval(n.value) for n in tree.body
            if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='_P_FIELDS' for t in n.targets))
        self.assertTrue({'pbt','pbm'}.issubset(fields),'出生材质必须随真实粒子存储和回收')
        source=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=='HourglassWidget')
        methods={'_newbuf','_p_alloc','_p_grow','_p_to_dicts','_p_from_dicts','_compact_after_hits'}
        cls=ast.ClassDef(name='Storage',bases=[],keywords=[],decorator_list=[],body=[n for n in source.body
            if isinstance(n,ast.FunctionDef) and n.name in methods])
        namespace={'_np':np if numpy_backend else None,'_P_FIELDS':fields}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[cls],type_ignores=[])),
                     'main.py:actual-particle-storage','exec'),namespace)
        w=namespace['Storage']();w.elapsed=99.;w._particle_motion_scale=9.;w.pn=2
        w._p_alloc(2)
        for name,values in {'pwp':[.2,.4],'ptl':[.02,.03],'pbt':[.05,1.25],
                            'pbm':[1.,2.],'psz':[1,2]}.items():getattr(w,name)[:]=values
        return w

    def test_impact_compaction_keeps_every_surviving_column_in_order(self):
        for numpy_backend in (True, False):
            with self.subTest(numpy_backend=numpy_backend):
                w = self.storage(numpy_backend)
                w._p_grow(6)
                w.pn = 6
                columns = [v for v in vars(w).values() if isinstance(v, (list, np.ndarray))]
                for index, values in enumerate(columns):
                    values[:6] = [index * 10 + i for i in range(6)]
                w._compact_after_hits([0, 2, 5])
                self.assertEqual(w.pn, 3)
                for index, values in enumerate(columns):
                    self.assertEqual(list(values[:3]), [index * 10 + i for i in (1, 3, 4)])
                w._compact_after_hits([0, 1, 2])
                self.assertEqual(w.pn, 0)

    def test_birth_time_and_scale_survive_actual_growth_and_dict_compaction(self):
        for numpy_backend in (True,False):
            with self.subTest(numpy_backend=numpy_backend):
                w=self.storage(numpy_backend);w._p_grow(5)
                np.testing.assert_array_equal(w.pbt[:2],[.05,1.25])
                np.testing.assert_array_equal(w.pbm[:2],[1.,2.])
                saved=w._p_to_dicts();w._p_from_dicts(saved[1:])
                self.assertEqual(w.pn,1)
                self.assertEqual((w.pwp[0],w.ptl[0],w.pbt[0],w.pbm[0]),(.4,.03,1.25,2.))
                # Existing injected dictionaries are initialized once, then
                # the next scalar fallback must preserve those birth fields.
                w._p_from_dicts([dict(x=0,y=100,vy=-50)])
                captured=(float(w.pbt[0]),float(w.pbm[0]))
                saved=w._p_to_dicts();w.elapsed=120.;w._particle_motion_scale=4.
                w._p_from_dicts(saved)
                self.assertEqual((float(w.pbt[0]),float(w.pbm[0])),captured)


class MoundSurfaceTests(unittest.TestCase):
    @staticmethod
    def quad(x0, y0, x1, y1, floor=0):
        return [x0, y0, 0, 0, x1, y1, 1, 0,
                x1, floor, 1, 1, x0, floor, 0, 1]

    def sample(self, xs, vertices, floor):
        self.assertTrue(hasattr(renderer, "mound_surface_at"),
                        "沙粒需要按实际堆面遮挡，不能越过沙堆表面绘制")
        return renderer.mound_surface_at(xs, vertices, floor)

    def test_samples_actual_piecewise_surface(self):
        vertices = self.quad(0, 10, 10, 20) + self.quad(10, 20, 20, 5)
        result = self.sample([0, 5, 10, 15, 20], vertices, 2)
        np.testing.assert_allclose(result, [10, 15, 20, 12.5, 5])

    def test_zero_width_quads_do_not_distort_surface(self):
        vertices = (self.quad(0, 10, 10, 20)
                    + self.quad(0, 999, 0, 999)
                    + self.quad(10, 20, 20, 5)
                    + [0] * 32)
        result = self.sample([0, 5, 10, 15, 20], vertices, 2)
        np.testing.assert_allclose(result, [10, 15, 20, 12.5, 5])

    def test_empty_or_degenerate_surface_uses_floor(self):
        for vertices in ([], [0] * 32):
            with self.subTest(vertices=vertices):
                result = self.sample([0, 5, 10], vertices, 2.5)
                np.testing.assert_array_equal(result, [2.5, 2.5, 2.5])


class ParticleFallbackTests(unittest.TestCase):
    def test_carrier_shader_failure_keeps_basic_grains(self):
        self.check_line_fallback(False,success=True,draw_counts=(1,0),carrier_failure=True)

    def test_carrier_mesh_failure_keeps_basic_grains(self):
        self.check_line_fallback(False,success=True,draw_counts=(1,0),carrier_mesh_failure=True)

    def test_explicit_full_failure_still_uses_line_pool(self):
        self.check_line_fallback(False,force_fail=True)

    def test_forced_carrier_failure_selects_basic_without_birth_arrays(self):
        self.check_line_fallback(False,success=True,draw_counts=(0,1,0),force_carrier=True)

    def test_list_storage_actual_draw_empty_single_and_chunk_retirement(self):
        for counts in ((0,),(1,),(8193,1,0)):
            with self.subTest(counts=counts):
                self.check_line_fallback(False,success=True,draw_counts=counts)

    def test_wide_stream_actual_draw_preserves_styled_particle_identity(self):
        self.check_line_fallback(False,success=True,draw_counts=(3,1,0),aperture_half=20.)
        self.check_line_fallback(False,success=True,draw_counts=(3,1,0),aperture_half=20.,carrier_failure=True)

    def test_birth_attribute_arrays_are_restored_after_other_contexts(self):
        self.check_line_fallback(False,success=True)

    def test_mesh_creation_failure_restores_attached_line_renderer(self):
        """首个 Mesh 失败晚于 shader 成功，不能留下脱离画布的 Line 池。"""
        self.check_line_fallback(True)

    def test_missing_material_restores_attached_line_renderer(self):
        self.check_line_fallback(False)

    def check_line_fallback(self,mesh_failure,success=False,draw_counts=None,carrier_failure=False,
                            carrier_mesh_failure=False,force_fail=False,force_carrier=False,
                            aperture_half=5.):
        class Canvas:
            def __init__(self):
                self.children = []

            def remove(self, item):
                self.children.remove(item)

            def insert(self, index, item):
                self.children.insert(index, item)

        class Context(dict):
            def __init__(self, *args, **kwargs):
                if carrier_failure and 'attribute vec4 vBirth;' in args[1]:
                    raise RuntimeError('synthetic carrier shader compile failure')
                super().__init__(sand_jump_y=1.,sand_mix_pin=-1.)

            def update_flow(self,*args):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class Widget:
            def __init__(self):
                self._cx = self._R_inner = self._upper_sand_bot = 1.0
                self._taper = {"in_pts": [(0.0, 1.0)]}
                self._sand_material = types.SimpleNamespace(texture=object()) if mesh_failure or success else None
                self.canvas = Canvas()
                self.reserved = False
                if draw_counts is not None:
                    n=max(draw_counts)
                    self._cx=200.;self._R_inner=170.;self._upper_sand_bot=400.
                    self._taper={'in_pts':[(45.,430.),((45.+3*aperture_half)/4.,423.5),
                                           (aperture_half,420.)],
                                 't_in':aperture_half,'y_bot':420.}
                    self._mound_carve=types.SimpleNamespace(_v=[])
                    self._lower_sand_bot=0.;self._lower_y_c=170.;self._neck_y=400.
                    from grain_style import neck_release_motion
                    self._neck_release=neck_release_motion(aperture_half,40.)
                    self._sand_flow_contexts=[object()]
                    self.elapsed=360000.125;self._particle_motion_scale=1.;self.pn=n
                    self.sand_base=(.7,.5,.2);self.sand_dark=(.4,.2,.1);self.sand_light=(.9,.7,.4)
                    self.px=(np.arange(n,dtype=float)%5+198.).tolist()
                    self.py=(np.arange(n,dtype=float)%180+100.).tolist()
                    self.pwp=(np.arange(n,dtype=float)*.1).tolist();self.psz=[1]*n
                    self.ptl=(.018+(np.arange(n)%100)*.0001).tolist()
                    self.pbt=(np.arange(n,dtype=float)*.001+359999.).tolist()
                    self.pbm=[1.]*n;self.pxo=(np.arange(n,dtype=float)%3-1.).tolist()

            def _build_dynamic_canvas(self):
                self.groups = [object(), object()]
                self._stream_pools = {i: (g, None, [])
                                      for i, g in enumerate(self.groups)}
                self.canvas.children[:] = self.groups

            def _draw_stream(self):
                self.line_drawn = True

            def get_mound_top_y(self):
                return self._lower_sand_bot

            def _reserve_stream_lines(self):
                self.reserved = True

        mesh_attempts=[]
        def create_mesh(*args, **kwargs):
            mesh_attempts.append(True)
            if mesh_failure or carrier_mesh_failure and len(mesh_attempts)==1:
                raise RuntimeError("synthetic Mesh allocation failure")
            return types.SimpleNamespace(**kwargs)

        graphics = types.ModuleType("kivy.graphics")
        graphics.Color = lambda *args: None
        callbacks=[]
        graphics.Callback = lambda function,**kwargs:callbacks.append(function)
        graphics.Mesh = create_mesh
        opengl = types.ModuleType("kivy.graphics.opengl")
        opengl.GL_CURRENT_PROGRAM = 0x8B8D
        opengl.glGetIntegerv = lambda name: [1]
        opengl.glGetAttribLocation = lambda program, name: {
            b"vPosition": 0, b"vTexCoords0": 1,
            b"vTone": 2, b"vSurface": 3,
            b"vBirth":4,b"vBirthBlend":5,
        }.get(name, -1)
        enabled=[]
        opengl.glEnableVertexAttribArray = enabled.append
        material = types.ModuleType("sand_flow_material")
        material.GRAIN_FRAGMENT_HEADER = ""
        material.SandFlowContext = Context
        with patch.dict(sys.modules, {"kivy.graphics": graphics,
                                      "kivy.graphics.opengl": opengl,
                                      "sand_flow_material": material}), \
                patch.dict(os.environ, {"HG_FLOW_FORCE_FAIL": "1" if force_fail else "",
                    "HG_FLOW_FORCE_CARRIER_FAIL":"1" if force_carrier else ""}), \
                patch.multiple(sys.modules[Widget.__module__],create=True,
                    SAND_MATERIAL_COARSE=3.,SAND_MATERIAL_GRAIN=.35,SAND_GRAIN_LEVEL_DEFAULT='test',
                    _grain_level=lambda _: (0.,3.),OUTLET_OVERLAP=2.,NECK_FREE_GEOM=False):
            renderer.install(Widget)
            widget = Widget()
            widget._build_dynamic_canvas()
            if success:
                basic=carrier_failure or carrier_mesh_failure or force_carrier
                stride=6 if basic else 11
                self.assertEqual(widget.flow_renderer,'particle_sprite_pool')
                self.assertEqual(widget._short_material_mode,'basic_grains' if basic else 'carrier')
                self.assertEqual(widget._particle_buffers[0].shape[1:],(4,stride))
                if basic:self.assertTrue(widget._short_material_error)
                self.assertTrue(callbacks,'实际Mesh必须恢复出生材质属性')
                for _other_context in range(2):
                    enabled.clear();callbacks[-1](None)
                    self.assertEqual(enabled,[0,1,2,3] if basic else [0,1,2,3,4,5],
                                     '其他绘制层禁用数组后，出生材质属性也必须重新启用')
                if draw_counts is not None:
                    if basic:del widget.pbt;del widget.pbm
                    for count in draw_counts:
                        widget.pn=count
                        widget._draw_stream()
                        self.assertEqual(widget._short_flow_state['position_style'],
                                         'coherent_core_plain_v11' if basic else 'coherent_core_v11')
                        self.assertTrue(all(isinstance(v,float) for v in widget._short_flow_context['short_texture_size']),
                                        'vec2纹理尺寸必须上传float，整数向量会走错误的uniform类型')
                        self.assertEqual(widget._short_flow_context['short_glass'],(45.,378.,370.,170.))
                        if not basic:
                            self.assertEqual(widget._short_flow_context['sand_throat'],
                                (380.,aperture_half,widget._short_flow_state['pitch'],420.))
                            self.assertEqual(widget._short_flow_context['sand_funnel'],(45.,422.))
                            self.assertEqual(widget._short_flow_context['sand_release'],widget._neck_release)
                        self.assertEqual(assert_particle_meshes(widget),count)
                        self.assertEqual(sum(widget._particle_counts),count)
                        for mesh,active in zip(widget._particle_meshes,widget._particle_counts):
                            uploaded=np.asarray(mesh.vertices).reshape(-1,4,stride)
                            self.assertTrue(np.all(uploaded[active:,:,:2]==-10000),
                                            '缩池后旧粒子的真实顶点必须清除')
                return
            self.assertEqual(len(mesh_attempts),2 if mesh_failure else 0,
                             "回退必须来自实际Mesh分配失败，不能被更早的测试替身错误冒充")
            self.assertEqual(widget.flow_renderer, "line_pool")
            self.assertTrue(widget.reserved)
            self.assertIsNone(widget._short_flow_context,
                              "Mesh 失败后仍会进入新渲染器，Line 回退没有接管")
            self.assertEqual(widget.canvas.children, widget.groups,
                             "回退 Line 池已从实际画布移除")
            widget._draw_stream()
            self.assertTrue(widget.line_drawn)


if __name__ == "__main__":
    unittest.main()
