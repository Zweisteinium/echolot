// The visualizer's ears in the room: the microphone in place of the song. It is only listened to: nothing is played,
// kept or sent.

const LOUD = -15, MOST = 38, HUSH = 15;  // (dB: how loud the room's loud moments are made, by how much at most, and how much less a room without a sound gets)
const clamp = (x, lo = 0, hi = 1) => Math.min(Math.max(x, lo), hi);

// how much louder (dB) the room is made, from its level (dB) once a frame. A microphone hears music far quieter than a
// file is, and without the browser's own levelling, which pumps. `top` is the room's loud, `low` its quiet: where the
// two are close and faint there is only noise, which must not be blown up into a show
export function leveller() {
  let top = 0, low = 0, now = 0, gain = 0, age = 0;
  return (dB, dt) => {
    if (dB < -85) return gain;  // (no sound at all: it is only starting, or muted)
    const toward = (from, to, s) => from + (to - from) * (1 - Math.exp(-dt / Math.min(s, age)));  // (at first it learns fast)
    age += dt;
    now = toward(now, dB, 0.08);
    top = toward(top, now, now > top ? 0.15 : 12);
    low = toward(low, now, now < low ? 0.3 : 25);
    const sounds = Math.max(clamp((top - low - 3) / 4), clamp((top + 50) / 12));
    const to = Math.min(LOUD - top, MOST) - HUSH * (1 - sounds);
    gain = toward(gain, to, to < gain ? 0.1 : 1.5);
    return gain;
  };
}

// asks for the microphone. `ears`: makes the visualizer's analysers in an audio context, `rate`: the samples per second
// they were set up for, `gone`: called when the microphone is taken away
export async function open(ears, rate, gone) {
  if (!navigator.mediaDevices?.getUserMedia) throw Object.assign(new Error(), { name: "InsecureError" });
  const stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false } });
  let ctx = null;
  const close = () => { stream.getTracks().forEach((track) => track.stop()); ctx?.close().catch(() => {}); };
  try {
    ctx = new (window.AudioContext || window.webkitAudioContext)({ latencyHint: "interactive", sampleRate: rate });
    ctx.resume().catch(() => {});
    const source = ctx.createMediaStreamSource(stream), gain = ctx.createGain(), level = Object.assign(ctx.createAnalyser(), { fftSize: 2048 });
    const heard = new Float32Array(level.fftSize), louder = leveller();
    source.connect(level);
    source.connect(gain);
    stream.getAudioTracks()[0].addEventListener("ended", gone);
    ctx.addEventListener("statechange", () => { if (ctx.state !== "running" && ctx.state !== "closed") ctx.resume().catch(() => {}); });
    let was = ctx.currentTime;
    const clock = () => {
      const time = ctx.currentTime, dt = Math.min(time - was, 0.25);
      if (dt > 0) {
        was = time;
        level.getFloatTimeDomainData(heard);
        const power = heard.reduce((sum, x) => sum + x * x, 0) / heard.length;
        gain.gain.value = 10 ** (louder(10 * Math.log10(power + 1e-12), dt) / 20);
      }
      return { time, paused: false, level: 1, muted: false, length: 0 };
    };
    return { ...ears(ctx, gain), ctx, clock, close };
  } catch (e) { close(); throw e; }
}
