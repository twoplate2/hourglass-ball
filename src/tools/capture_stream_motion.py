"""Real hidden PC GL sequence with exact per-frame geometry and logical time.

The default is a fixed-step appearance probe, not a frame-rate benchmark or
wall-clock recording. --benchmark additionally measures real offscreen work.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import random
import sys
import tempfile
import time

from verify_short_grain_runtime import load_module, native_hidden_check, source_manifest

ROOT = Path(__file__).resolve().parents[2]


def capture(args):
    args.output.mkdir(parents=True, exist_ok=False)
    helper = load_module("motion_capture_helpers", ROOT / "src/tools/material_visual_probe.py")
    if args.seed is not None:
        helper.SEED = args.seed
    report = dict(completed=False, opening_seed=args.seed, volume_audit=args.volume_audit, frames=[], timing="fixed logical steps; real GL pixels; not FPS",
                  source_files=source_manifest(args.runtime, helper), dimensions=[args.width,args.height])
    target = args.output / "motion.json"
    def save():
        target.write_text(json.dumps(report,indent=2),encoding="utf-8")
    save()
    with tempfile.TemporaryDirectory(dir=args.output, prefix="isolated-") as isolated:
        for k in list(os.environ):
            if k.startswith("HG_"): del os.environ[k]
        os.environ.update(KIVY_HOME=isolated,KIVY_NO_ARGS="1",KIVY_NO_CONFIG="1",KIVY_NO_FILELOG="1",
                          KIVY_WINDOW="sdl2",KIVY_METRICS_DENSITY="1",KIVY_METRICS_FONTSCALE="1",
                          HG_SPLASH_RENDERER="batch",HG_NECK_RENDERER="batch")
        sys.dont_write_bytecode=True
        from kivy.config import Config
        Config.set("graphics","window_state","hidden")
        Config.set("graphics","width",str(args.width));Config.set("graphics","height",str(args.height))
        from kivy.core.window import Window
        from kivy.clock import Clock
        from kivy.graphics import Fbo,ClearColor,ClearBuffers
        from kivy.graphics.transformation import Matrix
        from PIL import Image
        report["hidden_at_creation"]=native_hidden_check(Window,Config)
        try:
            sys.path[:0]=[str(args.runtime/"src/app"),str(args.runtime/"src"),str(args.runtime)]
            if args.b13_path:
                import b13_stream
                # The 3.64 visual reference predates the fixed-grid path.
                renderer = getattr(b13_stream, {"fixed": "FixedGpuStream",
                                                "texture": "TextureStream",
                                                "hybrid": "HybridStream"}[args.b13_path])
                if args.b13_path != "fixed":
                    b13_stream.stream_for_renderer = lambda _gpu: renderer
            game=load_module("motion_runtime",args.runtime/"main.py")
            now=[helper.EPOCH]
            class FakeTime:
                @staticmethod
                def perf_counter(): return now[0]
                def __getattr__(self,name):return getattr(time,name)
            game.time=FakeTime()
            game.config_path=lambda:str(Path(isolated)/"settings.json")
            for name in ("_make_sound_proxy","_make_completion_sound","_load_voice_bank",
                         "_play_sound","_play_completion_sound","_voice_say","_schedule_completion_popup"):
                setattr(game.HourglassWidget,name,helper.named_noop(name))
            random.seed(helper.SEED)
            w=game.HourglassWidget(size=(args.width,args.height),pos=(0,0))
            for fn in (w.tick,w._load_voice_bank,w._on_size):Clock.unschedule(fn)
            pending=getattr(w,"_geom_pending",None)
            if pending:pending.cancel();w._geom_pending=None
            w.completion_enabled=False
            if args.b13_path == "fixed":
                w.set_fixed_grid(True)
            w._rebuild_height_table()
            w.set_grain_level(str(args.grain));w.set_duration(args.period);w.reset();w._rebuild_height_table()
            name,base,dark,light=game.SAND_PRESETS[args.color]
            w.set_sand_color(base,dark,light)
            w.set_sand_grain(.35);w._front_seed=.75
            while w._warm_queue:w._warm_batches_step()
            random.seed(helper.SEED)
            if game._np is not None:game._np.random.seed(helper.SEED)
            w.last_frame,w.last_tick=helper.EPOCH,None
            trace=None
            if args.trace:
                from test_particle_continuity import snapshot,ContinuityTrace,assert_particle_meshes
                trace=ContinuityTrace()
                original_update=w.update_particles
                def tracked_update(dt,flow_dt=None):
                    before=snapshot(w)
                    original_update(dt,flow_dt=flow_dt)
                    trace.observe(before,snapshot(w),dt if flow_dt is None else flow_dt,
                        spread_ratio=game.STREAM_SPREAD_RATIO,kill_inset=game.KILL_INSET)
                w.update_particles=tracked_update
            if args.wrap:
                import short_grain_stream as stream
                half=w._taper["t_in"];pitch=stream.grain_pitch(w._R_inner,game.SAND_MATERIAL_COARSE)
                outlet=2*w._neck_y-w._taper["y_bot"]
                rate=stream.motion_parameters(half,pitch,outlet-(w._lower_y_c-w._R_inner),w._particle_motion_scale)[2]
                boundary=4096/rate if args.wrap=="birth" else 256/3
                args.start=boundary-args.seconds/2
                report["boundary_time"]=boundary
                report["boundary_type"]=args.wrap
            if args.seed is not None:
                w._opening_seed = args.seed
            w.toggle()
            if args.seed is not None and w._opening_seed != args.seed:
                raise RuntimeError("Opening seed did not take effect")
            if args.b13_path:
                report["b13_path"] = type(w._b13_mesh).__name__
                if type(w._b13_mesh) is not renderer:
                    raise RuntimeError("Requested B13 path was not used")
            logical=0.0
            def advance(target_time):
                nonlocal logical
                draw=w.redraw;w.redraw=lambda:None
                try:
                    while logical+1e-10<target_time:
                        prev=logical;logical=min(target_time,prev+1/120)
                        now[0]=helper.EPOCH+logical;w.tick(logical-prev)
                finally:w.redraw=draw
            fbo=Fbo(size=(args.width,args.height),with_stencilbuffer=True)
            fbo["projection_mat"]=Matrix().view_clip(0,args.width,0,args.height,-1,1,0)
            fbo["modelview_mat"]=Matrix()
            with fbo:ClearColor(*game.hex_rgb(game.BG_COLOR),1);ClearBuffers()
            stream_fbo = None
            if args.stream_mask:
                if w._short_flow_context is None:
                    raise RuntimeError("Stream-only proof requires the actual short context")
                stream_fbo=Fbo(size=(args.width,args.height),with_stencilbuffer=True)
                stream_fbo['projection_mat']=Matrix().view_clip(0,args.width,0,args.height,-1,1,0)
                stream_fbo['modelview_mat']=Matrix()
                with stream_fbo:ClearColor(*game.hex_rgb(game.GLASS_FILL),1);ClearBuffers()
                report['stream_only_scope']='Same actual short context and clock on glass background; excludes splash and other layers'
            # Old captures keep the linear contract. Identify the selected
            # implementation, never fit the expected flow to recorded mass.
            if getattr(game, "FLOW_RENDERER", None) == "b13" and hasattr(w, "_last_release_time"):
                report["outlet_profile"] = "swept-volume-v1"
                if hasattr(w, "_outlet_flow"):
                    report["outlet_profile"] = getattr(w._outlet_flow(), "release_profile", "swept-volume-v2")
                    report["release_end"] = w._transfer_timing()[1]
            report.update(version=game.APP_VERSION,renderer=w.flow_renderer,grain=args.grain,period=args.period,
                          color=args.color,
                          sample_rate=args.fps,expected_frames=round(args.seconds*args.fps)+1)
            crop=(0,0,args.width,args.height)
            if args.crop_stream:
                half=w._taper["t_in"]
                outlet=args.height-(2*w._neck_y-w._taper["y_bot"])
                crop=(max(0,int(w._cx-2*half)),max(0,int(outlet-2*half)),
                      min(args.width,int(w._cx+2*half)+1),args.height)
                report["canvas_dimensions"]=[args.width,args.height]
                report["crop_box"]=list(crop)
                report["dimensions"]=[crop[2]-crop[0],crop[3]-crop[1]]
            tail_trace = None
            tail_start = max(.60*args.period, min(args.period-1.5, .82*args.period))
            for i in range(report["expected_frames"]):
                t=args.start+i/args.fps
                if getattr(args, "tail_audit", False) and tail_trace is None and t >= tail_start:
                    from tail_audit import TailTrace
                    tail_trace = TailTrace(w,args.output)
                advance(t);w.redraw()
                if args.b13_path and w._bore_color.a != float(w.get_remaining() <= .001):
                    raise RuntimeError(f"Glass marks disagree with timer at {t:.6f}s")
                if trace:assert_particle_meshes(w)
                hidden=native_hidden_check(Window,Config)
                fbo.add(w.canvas)
                try:fbo.draw();raw=bytes(fbo.pixels)
                finally:fbo.remove(w.canvas)
                im=Image.frombytes("RGBA",(args.width,args.height),raw).transpose(Image.Transpose.FLIP_TOP_BOTTOM).convert("RGB")
                if args.crop_stream:
                    if i==0:im.save(args.output/"overview.png")
                    im=im.crop(crop)
                name="%04d.png"%i;im.save(args.output/name)
                geo=dict(cx=float(w._cx)-crop[0],crown_y=args.height-w._upper_y_c-w._R_inner-crop[1],
                         outlet_y=args.height-(2*w._neck_y-w._taper["y_bot"])-crop[1],
                         surface_y=args.height-w.get_mound_top_y()-crop[1],half_width=w._taper["t_in"],
                         radius=w._R_inner,lower_radius=getattr(w, "_lower_radius", w._R_inner),
                         background_rgb=[c*255 for c in game.hex_rgb(game.GLASS_FILL)])
                report["frames"].append(dict(time=t,file=name,geometry=geo,native_hidden=hidden,
                    sha256=hashlib.sha256((args.output/name).read_bytes()).hexdigest(),elapsed=w.elapsed,
                    draw_state=dict(getattr(w,"_short_flow_state",{}))))
                if hasattr(w, "sand_transfer_state"):
                    report["frames"][-1]["transfer"] = w.sand_transfer_state()
                if args.b13_path and type(w._b13_mesh) is not renderer:
                    raise RuntimeError("B13 path changed during capture")
                if args.volume_audit:
                    frame = report["frames"][-1]
                    frame["carrier_mass"] = math.fsum(w.pmass[:w.pn]) + w._sand_pending
                    if tail_trace is not None:
                        tail_trace.frame(i,t)
                    if t >= report.get("release_end", args.period) or tail_trace is not None:
                        # Render a paired view without the free jet. Do not tick,
                        # redraw the widget or advance any random state in between.
                        stream = w._short_flow_context
                        index = w.canvas.children.index(stream)
                        w.canvas.remove(stream)
                        try:
                            fbo.add(w.canvas)
                            try:
                                fbo.draw()
                                without = bytes(fbo.pixels)
                            finally:
                                fbo.remove(w.canvas)
                        finally:
                            w.canvas.insert(index, stream)
                        off = args.output / ("%04d-no-stream.png" % i)
                        image = Image.frombytes("RGBA", (args.width, args.height), without)
                        image.transpose(Image.Transpose.FLIP_TOP_BOTTOM).convert("RGB").save(off)
                        frame["no_stream"] = off.name
                        frame["no_stream_sha256"] = hashlib.sha256(off.read_bytes()).hexdigest()
                if stream_fbo is not None:
                    stream_fbo.add(w._short_flow_context)
                    try:stream_fbo.draw();stream_raw=bytes(stream_fbo.pixels)
                    finally:stream_fbo.remove(w._short_flow_context)
                    stream_image=Image.frombytes('RGBA',(args.width,args.height),stream_raw).transpose(Image.Transpose.FLIP_TOP_BOTTOM).convert('RGB').crop(crop)
                    stream_name='%04d-stream.png'%i;stream_image.save(args.output/stream_name)
                    report['frames'][-1].update(stream_file=stream_name,stream_sha256=hashlib.sha256((args.output/stream_name).read_bytes()).hexdigest())
                if trace:
                    from check_particle_release import require_stream_pixels
                    require_stream_pixels(report["frames"][-1],args.output)
                if i % (300 if args.volume_audit else 30) == 0:
                    save()
                    print("MOTION_FRAME", i, flush=True)
            if tail_trace is not None:
                report["tail_trace"]=tail_trace.finish()
            report["final_physics"]=helper.physical_state(w,game)
            if trace:report["continuity"]=dict(passed=True,births=trace.births,
                contacts=trace.contacts,survivor_steps=trace.survivor_steps,mesh_frames=len(report["frames"]))
            if args.benchmark:
                from benchmark_particle_renderer import run_benchmark
                def prepare_round(index):
                    nonlocal logical
                    w.reset();logical=0.0;now[0]=helper.EPOCH
                    random.seed(helper.SEED)
                    if game._np is not None:game._np.random.seed(helper.SEED)
                    w._front_seed=.75;w.last_frame,w.last_tick=helper.EPOCH,None
                    if args.seed is not None:
                        w._opening_seed = args.seed
                    w.toggle();advance(args.start)
                def draw_frame():
                    native_hidden_check(Window,Config)
                    fbo.add(w.canvas)
                    try:fbo.draw()
                    finally:fbo.remove(w.canvas)
                if trace:raise ValueError("Do not include continuity tracing overhead in benchmark")
                report["benchmark"]=run_benchmark(w,draw_frame,now,1/60,args.output/"timing.json",
                    prepare_round=prepare_round,metadata=dict(seed=helper.SEED,renderer=w.flow_renderer))
            report["source_files_end"]=source_manifest(args.runtime,helper)
            report["hidden_at_finish"]=native_hidden_check(Window,Config)
            report["completed"]=report["source_files"]==report["source_files_end"]
            save()
        finally:Window.close()
    print("MOTION_CAPTURE_DONE",target)


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--runtime",type=Path,default=ROOT);p.add_argument("--output",type=Path,required=True)
    p.add_argument("--width",type=int,default=540);p.add_argument("--height",type=int,default=924)
    p.add_argument("--start",type=float,default=8);p.add_argument("--seconds",type=float,default=4)
    p.add_argument("--fps",type=int,default=60);p.add_argument("--grain",type=int,default=3)
    p.add_argument("--period",type=float,default=50)
    p.add_argument("--color",type=int,choices=range(6),default=0)
    p.add_argument("--wrap",choices=("birth","shape"))
    p.add_argument("--crop-stream",action="store_true",help="Lossless stream ROI in each original FBO frame; save full first frame too")
    p.add_argument("--trace",action="store_true")
    p.add_argument("--stream-mask",action="store_true",help="Also capture the actual short context alone at every same-state frame")
    p.add_argument("--benchmark",action="store_true")
    p.add_argument("--seed", type=int, help="Set both the opening seed and random streams")
    p.add_argument("--b13-path", choices=("texture", "hybrid", "fixed"), help="Select the PC B13 renderer")
    p.add_argument("--tail-audit", action="store_true",
                   help="Include pre-bell pairs and a trace of impacts, geometry and optical samples")
    p.add_argument("--volume-audit", action="store_true",
                   help="Save mass samples and same-clock post-deadline frames without the stream")
    args=p.parse_args();args.runtime=args.runtime.resolve();args.output=args.output.resolve()
    if args.tail_audit:
        args.volume_audit = True
    if args.volume_audit and (args.start != 0 or args.color != 0 or args.crop_stream
                              or args.wrap or args.seconds <= args.period or not args.b13_path):
        p.error("Volume audit needs --b13-path, full gold frames from 0 through settling")
    capture(args)
