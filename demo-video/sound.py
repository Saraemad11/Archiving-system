"""Original music bed and interface sounds for the demo film, synthesised from scratch (no samples, no licences).

make_score(total, cues) -> stereo float32 @ 48 kHz
  calm D-major progression (Dmaj9 – Bm11 – Gmaj7 – Asus) at 88 BPM: warm pad and soft piano in the intro,
  bass, a light pulse and arpeggios once the walkthrough starts, bell lifts at the key reveals, and a
  long resolving chord at the end.
sfx(kind) -> mono float32: click, type, whoosh, scan, chime
"""
import numpy as np
from scipy.signal import butter, fftconvolve, sosfilt

SR = 48000
BPM = 88
BEAT = 60 / BPM
BAR = 4 * BEAT
rng = np.random.default_rng(7)


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def t_(d):
    return np.arange(int(d * SR)) / SR


def env_ar(n, a, r, sustain_end=None):
    e = np.ones(n)
    na, nr = max(1, int(a * SR)), max(1, int(r * SR))
    e[:na] = np.linspace(0, 1, na) ** 1.5
    if nr < n:
        e[-nr:] *= np.linspace(1, 0, nr) ** 1.3
    return e


def lp(x, fc, order=2):
    return sosfilt(butter(order, fc / (SR / 2), "low", output="sos"), x)


def hp(x, fc, order=2):
    return sosfilt(butter(order, fc / (SR / 2), "high", output="sos"), x)


# ------------------------------------------------------------------ instruments
def piano(m, dur, vel=0.5):
    f = hz(m)
    t = t_(dur + 1.6)
    x = np.zeros_like(t)
    for n in range(1, 9):
        fn = n * f * np.sqrt(1 + 0.00035 * n * n)
        if fn > 16000:
            break
        x += (1 / n ** 1.35) * np.sin(2 * np.pi * fn * t + rng.uniform(0, 6.28)) * np.exp(-t * (0.9 + 0.55 * n) * (1 + f / 1200))
    x *= env_ar(len(t), 0.004, 0.25)
    rel = np.ones_like(t)
    k = int(dur * SR)
    if k < len(t):
        rel[k:] = np.exp(-(t[k:] - t[k]) * 6)
    noise = lp(rng.standard_normal(len(t)), 2500) * np.exp(-t * 90) * 0.05
    return (x * rel + noise) * vel * 0.32


def bell(m, vel=0.4, dur=3.0):
    f = hz(m)
    t = t_(dur)
    x = np.zeros_like(t)
    for ratio, amp, dec in ((1, 1, 1.1), (2.01, 0.35, 2.0), (3.0, 0.18, 3.2), (4.2, 0.08, 4.5)):
        x += amp * np.sin(2 * np.pi * f * ratio * t) * np.exp(-t * dec)
    return x * env_ar(len(t), 0.003, 0.3) * vel * 0.22


def pad(notes, dur, vel=0.5, att=1.6, rel=2.0):
    t = t_(dur + rel)
    x = np.zeros_like(t)
    for m in notes:
        f = hz(m)
        for det in (-0.07, 0.0, 0.07):  # semitone fractions: slow chorus
            fd = f * 2 ** (det / 12)
            ph = rng.uniform(0, 6.28)
            for n in range(1, 10):
                if n * fd > 7000:
                    break
                x += (1 / n ** 1.8) * np.sin(2 * np.pi * n * fd * t + ph * n)
    x /= max(1, len(notes)) * 3
    trem = 1 + 0.06 * np.sin(2 * np.pi * 0.23 * t + rng.uniform(0, 6))
    e = env_ar(len(t), att, rel)
    return lp(x * trem * e, 2200) * vel * 0.9


def bass(m, dur, vel=0.6):
    f = hz(m)
    t = t_(dur + 0.3)
    x = np.sin(2 * np.pi * f * t) + 0.25 * np.sin(4 * np.pi * f * t) + 0.08 * np.sin(6 * np.pi * f * t)
    e = env_ar(len(t), 0.012, 0.3) * (0.75 + 0.25 * np.exp(-t * 3))
    return lp(x * e, 900) * vel * 0.42


def kick(vel=0.6):
    t = t_(0.45)
    f = 44 + 38 * np.exp(-t * 28)
    ph = 2 * np.pi * np.cumsum(f) / SR
    return np.sin(ph) * np.exp(-t * 9) * vel * 0.55


def hat(vel=0.3):
    t = t_(0.09)
    return hp(rng.standard_normal(len(t)), 7000) * np.exp(-t * 60) * vel * 0.07


# ------------------------------------------------------------------ score
CHORDS = [  # (bass, pad voicing, arpeggio tones)
    (38, [50, 57, 64, 66, 73], [62, 66, 69, 73, 76]),   # Dmaj9
    (35, [47, 54, 62, 64, 69], [59, 62, 66, 69, 71]),   # Bm11
    (31, [43, 50, 59, 62, 66], [62, 66, 67, 71, 74]),   # Gmaj7
    (33, [45, 52, 57, 62, 64], [61, 64, 69, 71, 73]),   # Asus4 → A
]
ARP = [0, 2, 1, 3, 2, 4, 3, 1]


def place(buf, x, at, gain=1.0, pan=0.0):
    i = int(at * SR)
    if i >= len(buf):
        return
    x = x[: len(buf) - i]
    lg, rg = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
    buf[i:i + len(x), 0] += x * gain * lg * 1.41
    buf[i:i + len(x), 1] += x * gain * rg * 1.41


def reverb(x, rt=2.3, mix=0.3):
    n = int(rt * SR)
    t = np.arange(n) / SR
    ir = np.stack([lp(rng.standard_normal(n), 5000) * np.exp(-t * 6.9 / rt) for _ in range(2)], 1)
    ir[: int(0.018 * SR)] = 0
    ir /= np.sqrt((ir ** 2).sum(0))
    wet = np.stack([fftconvolve(x[:, c], ir[:, c])[: len(x)] for c in range(2)], 1)
    return x * (1 - mix) + wet * mix * 1.6


def make_score(total, cues):
    """cues: groove (s) when the pulse starts, lifts [s...] for bell accents, outro (s) when drums stop"""
    groove, outro, lifts = cues.get("groove", 10.0), cues.get("outro", total - 8), cues.get("lifts", [])
    L = int((total + 4) * SR)
    dry, wet_src, drums = np.zeros((L, 2)), np.zeros((L, 2)), np.zeros((L, 2))
    nbars = int(np.ceil(total / BAR)) + 1
    for b in range(nbars):
        t0 = b * BAR
        if t0 >= total - 0.5:
            break
        ci = (b // 2) % 4
        bs, voicing, tones = CHORDS[ci]
        last = t0 + BAR >= outro and t0 >= outro - BAR
        if b % 2 == 0:  # pad per chord (two bars)
            place(wet_src, pad(voicing, 2 * BAR + 0.4, vel=0.42 if t0 < groove else 0.36), t0, 1.0)
        # piano: quarter notes in the intro, eighth-note arpeggios in the groove
        if t0 + BAR <= groove:
            for k in range(4):
                m = tones[ARP[(k * 2) % 8]]
                place(wet_src, piano(m, BEAT * 0.9, vel=0.42 + 0.06 * (k == 0)), t0 + k * BEAT, 1.0, pan=0.25 * np.sin(k))
        elif t0 < outro:
            for k in range(8):
                m = tones[ARP[k]] + (12 if (b % 4 == 3 and k >= 6) else 0)
                v = 0.34 + 0.1 * (k % 2 == 0) + 0.06 * (k == 0)
                place(wet_src, piano(m, BEAT * 0.45, vel=v), t0 + k * BEAT / 2, 1.0, pan=0.35 * np.sin(k * 1.3 + b))
        # bass and pulse in the groove
        if groove <= t0 < outro:
            place(dry, bass(bs + 12, BEAT * 1.9, vel=0.55), t0, 1.0)
            place(dry, bass(bs + 12, BEAT * 1.4, vel=0.45), t0 + 2 * BEAT, 1.0)
            for k in (0, 2):
                place(drums, kick(0.55 if k == 0 else 0.42), t0 + k * BEAT, 1.0)
            for k in range(4):
                place(drums, hat(0.3 + 0.15 * (k % 2)), t0 + k * BEAT + BEAT / 2, 1.0, pan=0.3)
    # bell lifts at the reveals (a rising D-major figure)
    for lt in lifts:
        for k, m in enumerate((74, 78, 81, 85)):
            place(wet_src, bell(m, vel=0.5 - 0.06 * k), lt + k * BEAT / 4, 1.0, pan=-0.3 + 0.2 * k)
    # outro: resolving Dmaj9 with a long tail
    place(wet_src, pad([38, 50, 57, 64, 66, 73, 78], 6.5, vel=0.5, att=1.2, rel=3.0), outro, 1.0)
    for k, m in enumerate((62, 66, 69, 73, 74)):
        place(wet_src, piano(m, 3.0, vel=0.45 - 0.04 * k), outro + 0.15 + k * BEAT * 0.5, 1.0, pan=-0.2 + 0.1 * k)
    place(dry, bass(38, 4.0, vel=0.5), outro, 1.0)
    mix = dry + reverb(wet_src, 2.6, 0.34) + drums
    mix = hp(mix.T, 30).T
    # gentle fades and level
    n = len(mix)
    fade_in = int(0.8 * SR)
    mix[:fade_in] *= np.linspace(0, 1, fade_in)[:, None]
    end = int(total * SR)
    tail = int(2.5 * SR)
    mix[end - tail:end] *= np.linspace(1, 0, tail)[:, None] ** 1.6
    mix = mix[:end]
    rms = np.sqrt((mix ** 2).mean())
    mix *= 0.11 / max(rms, 1e-6)
    return np.tanh(mix * 1.1).astype(np.float32)


# ------------------------------------------------------------------ interface sounds
def sfx(kind):
    if kind == "click":
        t = t_(0.06)
        return (hp(rng.standard_normal(len(t)), 2500) * np.exp(-t * 160) * 0.25 + np.sin(2 * np.pi * 1900 * t) * np.exp(-t * 120) * 0.12).astype(np.float32)
    if kind == "type":
        t = t_(0.035)
        return (hp(rng.standard_normal(len(t)), 3500) * np.exp(-t * 230) * rng.uniform(0.08, 0.13)).astype(np.float32)
    if kind == "whoosh":
        t = t_(0.7)
        x = rng.standard_normal(len(t))
        e = np.sin(np.pi * np.clip(t / 0.7, 0, 1)) ** 2
        lo = lp(x, 900) * e
        hi = hp(lp(x, 4000), 1200) * e * np.linspace(0.2, 1, len(t))
        return ((lo * 0.5 + hi * 0.35) * 0.18).astype(np.float32)
    if kind == "scan":
        t = t_(0.9)
        sweep = hp(rng.standard_normal(len(t)), 3000) * np.exp(-((t - 0.35) / 0.25) ** 2) * 0.05
        beep = np.zeros_like(t)
        for at, f in ((0.62, 1568), (0.7, 2093)):
            tt = np.clip(t - at, 0, None)
            beep += np.sin(2 * np.pi * f * tt) * np.exp(-tt * 18) * (t >= at) * 0.16
        return (sweep + beep).astype(np.float32)
    if kind == "chime":
        return (bell(81, 0.6, 2.0) + bell(88, 0.4, 2.0)).astype(np.float32)
    raise KeyError(kind)


if __name__ == "__main__":
    from scipy.io import wavfile
    s = make_score(60.0, {"groove": 10.0, "outro": 52.0, "lifts": [24.0, 38.0]})
    wavfile.write("work/score_preview.wav", SR, (s * 32767).astype(np.int16))
    print("ok", s.shape, float(np.abs(s).max()))
