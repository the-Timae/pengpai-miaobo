"""engine.py —— 实时 4.0 引擎：2.0 输入 -> 四路独立 AAC -> 四台音箱

  python engine.py gen  demo_stereo.wav 40
  python engine.py file demo_stereo.wav --vol 80 --rear -4
  python engine.py loop "扬声器" --vol 80
"""
import sys, os, re, time, subprocess, threading, struct, math, collections, json, warnings
from fractions import Fraction
import numpy as np
import av
import mkstream as M

# WASAPI 回环在设备切换/重缓冲时会刷这条警告，属于正常抖动，不要让日志被它刷屏
warnings.filterwarnings("ignore", message="data discontinuity in recording")
warnings.filterwarnings("ignore", module=r"soundcard(\..*)?")
_orig_showwarning = warnings.showwarning
def _quiet_showwarning(message, category, filename, lineno, file=None, line=None):
    # soundcard 在采集线程内部直接 warnings.warn，filter 偶尔被它重置；这里从输出口再兜一层
    if category.__name__ == "SoundcardRuntimeWarning" or "data discontinuity in recording" in str(message):
        return
    _orig_showwarning(message, category, filename, lineno, file, line)
warnings.showwarning = _quiet_showwarning

SR = 48000
# AAC 一帧固定 1024 个采样点（21.33ms）。分块必须等于 1024，否则编码器每两拍才吐一包，
# 包与包之间会空一拍，听起来就是卡顿、也压不稳延迟。21.33ms 就是这套协议的下限。
FRAME = 1024
FRAME_DT = FRAME / SR

# Windows 默认 sleep 粒度约 15.6ms：10.67ms 的节拍会被拉成 20ms，
# 结果整条链路只跑一半速度、缓冲越堆越多（卡顿+延迟暴涨）。必须把定时器精度提到 1ms。
try:
    import ctypes
    ctypes.windll.winmm.timeBeginPeriod(1)
except Exception:
    pass
HOOK = os.path.dirname(os.path.abspath(__file__))
PY = sys.executable


def _local_ip(target=None):
    """取本机到目标（某台音箱 / 默认网关）的局域网 IPv4。"""
    dst = target or '8.8.8.8'
    try:
        import socket
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((dst, 8899))
            ip = s.getsockname()[0]
        finally:
            s.close()
        if ip and not ip.startswith('127.'):
            return ip
    except Exception:
        pass
    return '127.0.0.1'


MYIP = _local_ip()
# 设备列表一律来自 layout.json（安装器扫描后自动写入）；这里不预置任何设备。
IPS = []
T_START = time.time()
T0P = time.perf_counter()
NAMES = ['前左', '前右', '后左', '后右']
# 声道角色：0=前左 1=前右 2=后左 3=后右（跟着 layout.json 走）
ROLES = [0, 1, 2, 3]
MODE = '4.0'
ACTIVE = [0, 1, 2, 3]
REALIGN_MIN = 0.0
MASTER = 0
try:
    _lay = json.load(open(os.path.join(HOOK, 'layout.json'), encoding='utf-8-sig'))
    _d = _lay.get('devices') or []
    if len(_d) >= 1:
        IPS = [str(x['ip']) for x in _d]
        NAMES = [str(x.get('name') or x['ip']) for x in _d]
        ROLES = [int(x.get('ch', i)) for i, x in enumerate(_d)]
        MODE = str(_lay.get('mode', '4.0'))
        REALIGN_MIN = float(_lay.get('realign_min', 0) or 0)
        MASTER = int(_lay.get('master', 0) or 0)
        if MASTER >= len(IPS) or MASTER < 0:
            MASTER = 0
        ACTIVE = [j for j in range(len(IPS))
                  if ROLES[j] >= 0 and (MODE != '2.0' or ROLES[j] in (0, 1))]
except Exception:
    pass
# 设备读进来之后再按"到第一台音箱的出口"算一次本机 IP，多网卡机器才不会选错网段
if IPS:
    MYIP = _local_ip(IPS[0])


# —— 立体声配对模式 ——
# 平板是把四台做成两个"立体声组合"：组内左右分离和同步由小米自己做，
# 发送端只对一个 master 投一路立体声。四路改两路，编码/发送/网络负载直接减半。
PAIR = ('--pairs' in sys.argv)
PAIR_CH = {0: (0, 1), 2: (2, 3)}
if PAIR and len(IPS) >= 4:
    ACTIVE = [0, 2]


def db2lin(db):
    return 10.0 ** (db / 20.0)


def adts(pkt, ch=1):
    n = len(pkt) + 7
    h2 = (1 << 6) | (3 << 2) | ((ch >> 2) & 1)
    h3 = ((ch & 3) << 6) | ((n >> 11) & 0x03)
    h4 = (n >> 3) & 0xFF
    h5 = ((n & 7) << 5) | 0x1F
    return bytes((0xFF, 0xF1, h2, h3, h4, h5, 0xFC)) + pkt


class Enc:
    def __init__(self, kbps=64, nch=1):
        self.nch = int(nch)
        self.c = av.CodecContext.create('aac', 'w')
        self.c.sample_rate = SR
        self.c.format = 'fltp'
        self.c.layout = 'mono' if self.nch == 1 else 'stereo'
        self.c.bit_rate = kbps * 1000
        self.c.open()

    def encode(self, blk):
        blk = np.asarray(blk, dtype=np.float32)
        if blk.ndim == 1:
            blk = blk.reshape(1, -1)
        n = blk.shape[0]
        f = av.AudioFrame.from_ndarray(np.ascontiguousarray(blk, dtype=np.float32),
                                      format='fltp', layout='mono' if n == 1 else 'stereo')
        f.sample_rate = SR
        f.pts = 0
        f.time_base = Fraction(1, SR)
        return [adts(bytes(p), n) for p in self.c.encode(f)]


class Packer:
    def __init__(self):
        self.seq = 0
        self.n = 0
        self.cc_es = 0
        self.cc_pcr = 0

    def pack(self, adts_frame, pts):
        hdr = b'\x00\x00\x01\xC0' + struct.pack('>H', 0) + b'\x80\x80\x05' + M.pts_bytes(pts)
        pes = hdr + adts_frame
        pes = pes[:4] + struct.pack('>H', len(pes) - 6) + pes[6:]
        blocks, self.cc_es = M.ts_packets_for_pes(M.PID_ES, self.cc_es, pes)
        if self.n % 6 == 0:
            blocks = [M.PAT, M.PMT, M.pcr_block(self.cc_pcr, pts)] + blocks
            self.cc_pcr = (self.cc_pcr + 1) & 0xF
        rtp = bytes((0x80, 0xA1)) + struct.pack('>H', self.seq & 0xFFFF) + \
              struct.pack('>I', pts) + struct.pack('>I', 0xDEADBEEF) + b''.join(blocks)
        self.seq += 1
        self.n += 1
        return bytes((0x24, 0x00)) + struct.pack('>H', len(rtp)) + rtp


class Delay:
    def __init__(self, n):
        self.buf = np.zeros(n)
        self.n = n

    def go(self, x):
        x = np.asarray(x)
        one = (x.ndim == 1)
        if one:
            x = x.reshape(1, -1)
        if self.buf.ndim == 1:
            self.buf = np.repeat(self.buf[None, :], x.shape[0], axis=0)
        both = np.concatenate([self.buf, x], axis=-1)
        self.buf = both[:, -self.n:]
        out = both[:, :x.shape[1]]
        return out[0] if one else out


def upmix(L, R, G, dl=None):
    mid = 0.5 * (L + R) * 0.85
    if dl is not None:
        mid = dl.go(mid)
    return np.stack([L * G[0], R * G[0], mid * G[1], mid * G[1]], axis=0)


RS = {'sil': 0, 'mirror': False}


class BQ(object):
    """二阶 Butterworth 高通（12dB/oct）。给后置做低音切除：
    四只音箱同时重放 40~120Hz、彼此又差几毫秒时，低频会叠成"拖沓 / 被拉长"，
    这是相位问题不是码率问题。低频只留前置，后置只出中高频，错位感立刻小一半。"""
    __slots__ = ('b0', 'b1', 'b2', 'a1', 'a2', 'z1', 'z2')

    def __init__(self, fc, sr=48000, q=0.70710678):
        w = 2.0 * math.pi * fc / sr
        c, s = math.cos(w), math.sin(w)
        al = s / (2.0 * q)
        a0 = 1.0 + al
        self.b0 = ((1.0 + c) / 2.0) / a0
        self.b1 = (-(1.0 + c)) / a0
        self.b2 = ((1.0 + c) / 2.0) / a0
        self.a1 = (-2.0 * c) / a0
        self.a2 = (1.0 - al) / a0
        self.z1 = 0.0
        self.z2 = 0.0

    def go(self, x):
        if len(x) == 0:
            return x
        b0, b1, b2, a1, a2 = self.b0, self.b1, self.b2, self.a1, self.a2
        z1, z2 = self.z1, self.z2
        out = np.empty(len(x), dtype=float)
        for i, v in enumerate(x.tolist()):
            y = b0 * v + z1
            z1 = b1 * v - a1 * y + z2
            z2 = b2 * v - a2 * y
            out[i] = y
        self.z1, self.z2 = z1, z2
        return out


def make_quad(src, G, dl=None, mode=None):
    """把输入整理成 4 声道 [前左, 前右, 后左, 后右]。

    - 源本身 >=4 声道：原样使用（真四声道，不做任何上混）
    - 源是立体声 + 4.0 模式：前=L/R，后=中置混响（原来的环绕感）
    - 源是立体声 + stereo_all(补全) 模式：后置镜像 L/R，四台都当立体声放
    """
    if src.shape[0] >= 6:
        # 5.1 / 7.1 常见排布：FL FR FC LFE BL BR (SL SR) → 取 FL FR BL BR
        quad = src[[0, 1, 4, 5]]
    elif src.shape[0] == 4:
        quad = src[:4]
    else:
        quad = None
    if quad is not None:
        quad = np.stack(quad, axis=0)
        f_e = float(np.sqrt((quad[0:2] ** 2).mean()))
        r_e = float(np.sqrt((quad[2:4] ** 2).mean()))
        # Windows 混音器把立体声塞进 4.0 声卡时只会填前两个声道，后置恒为数字静音，
        # 结果后置两台音箱完全没声。这里按能量自动判定：后置持续无信号 → 后置镜像前置；
        # 源真的是四声道（后置有内容）→ 保持真 4.0。
        if f_e > 1e-4 and r_e < max(2e-5, f_e * 0.02):
            RS['sil'] += 1
        elif r_e > max(1e-4, f_e * 0.05):
            RS['sil'] = 0
            if RS['mirror']:
                RS['mirror'] = False
                print('== 后置通道有内容：切回真四声道 ==', flush=True)
        if RS['sil'] >= 10 and not RS['mirror']:
            RS['mirror'] = True
            print('== 检测到立体声源（后置静音）：后置镜像前置，四台同时出声 ==', flush=True)
        if RS['mirror']:
            quad = quad.copy()
            quad[2] = quad[0]
            quad[3] = quad[1]
        quad[0] *= G[0]
        quad[1] *= G[0]
        quad[2] *= G[1]
        quad[3] *= G[1]
        return quad
    if src.shape[0] == 1:
        L = R = src[0]
    else:
        L, R = src[0], src[1]
    m = mode or MODE
    if m in ('stereo_all', '2.0all', 'stereo'):
        return np.stack([L * G[0], R * G[0], L * G[1], R * G[1]], axis=0)
    return upmix(L, R, G, dl)


def gen_stereo(path, dur=40.0):
    import wave
    n = int(SR * dur)
    t = np.arange(n) / SR
    chord = np.zeros(n)
    for f, a in [(220.0, .16), (277.18, .13), (329.63, .11), (440.0, .07)]:
        chord += a * np.sin(2 * np.pi * f * t)
    chord *= 0.55 + 0.45 * np.sin(2 * np.pi * 0.06 * t)
    mel = np.zeros(n)
    notes = [523.25, 587.33, 659.25, 783.99, 880.0, 783.99, 659.25, 587.33]
    for k in range(int(dur)):
        seg, ln = int(k * SR), int(SR * 0.9)
        tt = np.arange(ln) / SR
        x = np.sin(2 * np.pi * notes[k % len(notes)] * tt) * np.exp(-tt / 0.35) * 0.22
        pan = 0.5 + 0.35 * math.sin(2 * math.pi * k / 8)
        e = min(n, seg + ln)
        mel[seg:e] += x[:e - seg] * pan
    L = chord + mel
    R = chord * 0.95 + np.concatenate([np.zeros(900), (chord * 0.0 + mel)[:-900]]) * 0.5
    st = np.clip(np.stack([L, R], axis=1), -1, 1)
    with wave.open(path, 'wb') as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((st * 32767).astype(np.int16).tobytes())
    print('stereo ->', path, dur, 's')


def src_layout(path):
    """读源的真实声道数：>=4 声道按原生四声道走，否则算立体声"""
    try:
        with av.open(path) as c:
            st = c.streams.audio[0]
            nb = int(st.layout.nb_channels or 2)
    except Exception:
        nb = 2
    return ('quad' if nb >= 4 else 'stereo'), nb


def load_file(path):
    lay, nb = src_layout(path)
    with av.open(path) as c:
        st = c.streams.audio[0]
        res = av.AudioResampler(format='fltp', layout=lay, rate=SR)
        buf = []
        for fr in c.decode(st):
            for rf in res.resample(fr):
                buf.append(rf.to_ndarray().reshape(nb, -1))
        for rf in res.resample(None):
            buf.append(rf.to_ndarray().reshape(nb, -1))
    return np.concatenate(buf, axis=1)


def file_thread(path, q):
    """流式解码：边解码边推块，不必等整首歌解码完，起播只等第一帧"""
    def push(acc):
        n = 0
        while acc.shape[1] >= FRAME:
            q.append(np.ascontiguousarray(acc[:, :FRAME]))
            acc = acc[:, FRAME:]
            n += 1
        return acc, n

    lay, nb = src_layout(path)
    with av.open(path) as c:
        st = c.streams.audio[0]
        print('== 源声道数 %d -> %s ==' % (nb, lay), flush=True)
        res = av.AudioResampler(format='fltp', layout=lay, rate=SR)
        acc = np.zeros((nb, 0))
        for fr in c.decode(st):
            for rf in res.resample(fr):
                acc = np.concatenate([acc, rf.to_ndarray().reshape(nb, -1)], axis=1)
            acc, _ = push(acc)
            while len(q) > 400:
                time.sleep(0.01)
        for rf in res.resample(None):
            acc = np.concatenate([acc, rf.to_ndarray().reshape(nb, -1)], axis=1)
    acc, _ = push(acc)
    q.append(None)


def loop_thread(name, q, ch_override=0):
    import soundcard as sc

    def find_mic(mics, want):
        w = (want or '').strip().lower()
        if not w:
            return None
        # 去掉名字里的声道后缀再比一次，避免“USB Audio”与实际名字细微差异导致找不到
        core = re.sub(r'\([^)]*channels?\)', '', w).strip()
        for m in mics:
            if w in str(m).lower():
                return m
        if core:
            for m in mics:
                if core in str(m).lower():
                    return m
        return None

    # 设备枚举有时会晚一拍（上一个枚举进程刚退出），给真实设备 3 秒回魂时间，
    # 不要一上来就误判“设备不存在”而切到远程音频。
    mics = []
    mic = None
    for attempt in range(15):
        mics = list(sc.all_microphones(include_loopback=True))
        # 未指定设备时（首次安装的默认状态）：优先挑 4 声道的虚拟线，
        # 而不是跟着系统默认输出跑。否则用户默认输出还是板载声卡，
        # 抓到的就是 2 声道立体声，四只音箱只能拿到两个声道。
        if not (name or '').strip():
            best = None
            for m in mics:
                nm = str(m).lower()
                chn = int(getattr(m, 'channels', 0) or 0)
                if chn >= 4 and ('cable' in nm or 'virtual' in nm or '\u865a\u62df' in nm):
                    best = m
                    break
            if best is not None:
                mic = best
                print('== \u81ea\u52a8\u9009\u62e9 4 \u58f0\u9053\u865a\u62df\u7ebf:', str(best), '==', flush=True)
                break
        # 跟随 Windows 当前默认输出。这样在远程桌面会话里抓“远程音频”、
        # 在本地控制台会话里抓 USB 音箱，不会因为配置里存了另一条设备名而抓到静音端点。
        try:
            spk = sc.default_speaker()
            dn = getattr(spk, 'name', str(spk))
            cand = find_mic(mics, dn)
            low = str(cand).lower() if cand is not None else ''
            if cand is not None and 'voicemeeter' not in low and 'cable' not in low:
                mic = cand
                print('== 回环跟随当前默认输出:', dn, '==', flush=True)
                break
        except Exception:
            pass
        mic = find_mic(mics, name)
        if mic is not None:
            break
        time.sleep(0.2)

    # 有些子进程里枚举列表会漏掉当前默认扬声器，但按端点 ID 仍能直接打开；
    # loops.json 由界面枚举时写入，优先按稳定 ID 找回真实设备。
    if mic is None:
        try:
            with open(os.path.join(HOOK, 'loops.json'), encoding='utf-8-sig') as f:
                known = json.load(f).get('devices', [])
            for e in known:
                if (name or '').lower() in str(e.get('name', '')).lower() and e.get('id'):
                    try:
                        mic = sc.get_microphone(id=str(e['id']), include_loopback=True)
                        print('== 列表里没枚举到，但按端点 ID 找回了:', str(mic), '==', flush=True)
                        break
                    except Exception as ex:
                        print('!! 按端点 ID 打开失败:', ex, flush=True)
        except Exception:
            pass

    def usable(m):
        s = str(m).lower()
        if 'voicemeeter' in s or 'cable' in s:
            return False
        return ('扬声器' in s or 'speaker' in s or '耳机' in s or 'headphone' in s or '音频' in s or 'audio' in s)

    if mic is None:
        # 1) 跟随 Windows 当前默认输出设备的回环。远程桌面会话里默认就是“远程音频”，
        #    它承载的就是这个会话正在播放的系统声音，不能当成坏设备排除。
        try:
            spk = sc.default_speaker()
            cand = find_mic(mics, getattr(spk, 'name', str(spk)))
            if cand is not None and usable(cand):
                mic = cand
                print('!! 回环设备「%s」不存在，已自动改用默认输出「%s」的回环' % (name, spk.name), flush=True)
        except Exception:
            pass
    if mic is None:
        # 2) 再退一步：找真实的扬声器/耳机回环，绝不抓 Voicemeeter 自己
        for m in mics:
            if usable(m):
                mic = m
                print('!! 回环设备「%s」不存在，已自动改用「%s」' % (name, m), flush=True)
                break
    if mic is None:
        print('!! 回环设备「%s」不存在，且没有找到可替代的真实扬声器回环' % name, flush=True)
        for m in mics:
            print('   可用:', str(m), flush=True)
        q.append(None)
        return
    print('== 实际回环设备:', str(mic), '==', flush=True)

    # 声道数：优先用界面里选定的声道数；否则名字里带 "(N channels)" 就按它来
    cap = int(getattr(mic, 'channels', 0) or 0)
    ch = 2
    if ch_override and ch_override >= 2:
        ch = max(2, min(8, int(ch_override)))
    else:
        mo = re.search(r'\((\d+)\s*channels?\)', str(mic))
        if mo:
            ch = max(2, min(8, int(mo.group(1))))
        elif cap >= 2:
            ch = min(8, cap)
    if cap >= 2 and ch > cap:
        print('!! 该回环设备实际只提供 %d 声道，无法按 %d 声道抓取；已退回 %d 声道，多余音箱按立体声展开' % (cap, ch, cap), flush=True)
        ch = cap
    print('== 抓取', str(mic), '声道', ch, flush=True)

    open_errors = []
    for try_ch in ([ch, 2] if ch != 2 else [2]):
        try:
            rec = mic.recorder(samplerate=SR, channels=try_ch, blocksize=FRAME)
            with rec as r:
                print('== 回环已打开（%d 声道）==' % try_ch, flush=True)
                while True:
                    q.append(np.ascontiguousarray(r.record(numframes=FRAME).T))
                    # 握手期间采集到的帧本来就要整段丢掉（起播只从“现在”开始算），
                    # 队列只保留最近 16 帧，避免堆出一大坨旧音频。
                    if len(q) > 16:
                        q.popleft()
        except Exception as ex:
            open_errors.append('%dch: %s' % (try_ch, ex))
            print('!! 回环采集中断（%s）' % ex, flush=True)
            time.sleep(0.25)
    print('!! 回环设备无法采集：' + '；'.join(open_errors), flush=True)
    q.append(None)


def _boost_priority():
    """把引擎提到高优先级：系统一忙，优先保证音频调度不被挤掉"""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetPriorityClass(k.GetCurrentProcess(), 0x00000080)   # HIGH_PRIORITY_CLASS
        k.SetThreadPriority(k.GetCurrentThread(), 2)            # THREAD_PRIORITY_HIGHEST
    except Exception:
        pass


def main():
    _boost_priority()
    try:
        import gc as _gc
        _gc.disable()          # 循环里不能有 GC 停顿（一次回收就是几毫秒=丢一拍）
    except Exception:
        pass
    mode = sys.argv[1]
    args = sys.argv[2:]
    # pre=1：只提前 1 帧(21ms)发。实测音箱会把“提前到的数据”变成自己的缓冲：
    # 提前 6 帧时，Move 有时缓冲 139ms 有时 0ms（每次会话都不一样），四台永远对不齐。
    # 把提前量压到 1 帧，音箱想深缓冲也没料，缓冲深度被物理限制在 ~20-40ms。
    opt = {'vol': 30.0, 'front': 0.0, 'rear': 0.0, 'lead': 18, 'pre': 1, 'start': 0.3, 'rdelay': 0.0, 'ch': 0,
           'abspts': 1.0, 'absoff': 60.0, 'ptsjump': 0.0, 'jumpat': 200, 'xhpf': 120.0, 'anchor': 120.0, 'anchor_gap': 0.26}
    rest, i = [], 0
    while i < len(args):
        if args[i].startswith('--'):
            opt[args[i][2:]] = float(args[i + 1]); i += 2
        else:
            rest.append(args[i]); i += 1

    if mode == 'gen':
        gen_stereo(rest[0], float(rest[1]) if len(rest) > 1 else 40.0)
        return

    # —— 时间戳时钟基 ——
    # 原来 PTS 从 0x1000 起递增：设备只知道"第几帧"，不知道"该在什么时刻播"，
    # 一卡顿各组缓冲深浅不同就永久错位。改成挂在真实时钟上的绝对基，
    # 设备按时刻播、慢的那台自己跳过过期帧就能追回来。先做开关，验证再说。
    ABSPTS = bool(opt['abspts'])
    XHPF = float(opt['xhpf'])
    ANCH = float(opt['anchor'])
    XH = {}
    STA = [0]
    ANC = [time.perf_counter(), 0]
    if XHPF > 0:
        print('== 分频: 后置高通 %.0fHz（低频只走前置）==' % XHPF, flush=True)
    PTSB = [int((time.perf_counter() - T0P + opt['absoff'] / 1000.0) * 90000) & 0xFFFFFFFF]
    JMP = [float(opt['ptsjump']), int(opt['jumpat']), False, 0]
    if ABSPTS:
        print('== 时间戳模式: 绝对时钟基 +%.0fms ==' % (opt['absoff']), flush=True)

    src = rest[0]
    # 音量真值尽早写盘：pc_cast 一起来就会读 live_vol.txt，写晚了它会拿到上一次会话的旧音量
    try:
        open(os.path.join(HOOK, 'live_vol.txt'), 'w').write(str(int(opt['vol'])))
    except Exception:
        pass
    g_master = 1.0
    g_front = db2lin(opt['front']) * g_master
    g_rear = db2lin(opt['rear']) * g_master

    q = collections.deque()
    if mode == 'file':
        nblk = 10 ** 9
        print('源 %s  (流式解码，首帧即可起播)' % src)
        threading.Thread(target=file_thread, args=(src, q), daemon=True).start()
    else:
        nblk = 10 ** 9
        threading.Thread(target=loop_thread, args=(src, q, int(opt.get('ch', 0))), daemon=True).start()

    procs = []
    start_muted = False
    # 不再支持"先连好链路再静音待机"：启动就是真播放，停止就拆会话。
    # 清掉上一次会话残留的控制标记，否则新一次起播会被旧的 stopall/recast 立刻打断
    for fn in os.listdir(HOOK):
        if fn == 'stopall.flag' or fn == 'recast.flag' \
                or (fn.startswith('stop_') and fn.endswith('.flag')) \
                or (fn.startswith('ready_') and fn.endswith('.flag')) or (fn.startswith('stall_') and fn.endswith('.flag')) \
                or (fn.startswith('lat_') and fn.endswith('.txt')):
            try:
                os.remove(os.path.join(HOOK, fn))
            except Exception:
                pass
    env = dict(os.environ, LEADF=str(int(opt['pre'])), PYTHONUNBUFFERED='1',
               ACH='2' if PAIR else '1')
    trims = [0.0, 0.0, 0.0, 0.0]
    for fn in ('trim_auto.json', 'trim.json'):
        try:
            td = json.load(open(os.path.join(HOOK, fn), encoding='utf-8-sig'))
            trims = [float(x) / 1000.0 for x in td.get('trim_ms', [0, 0, 0, 0])]
            print('== 逐台对齐延时(ms): ' + ' '.join('%.0f' % (t * 1000) for t in trims) +
                  ('（自动实测）' if fn == 'trim_auto.json' else '') + ' ==')
            break
        except Exception:
            continue
    if MASTER < len(IPS):
        print('== 主箱: %s（%s）==' % (NAMES[MASTER], IPS[MASTER]))
    # 逐台对齐改在引擎里做（按采样点延时），四个发送进程完全同拍，
    # 不再靠各自 sleep(TRIM) 错开起播——那样一暂停/恢复就会把偏移搞乱。
    tmin = min(trims) if trims else 0.0
    DLY = [Delay(max(1, int(round((t - tmin) * SR)))) if (t - tmin) > 0.0002 else None
           for t in trims]
    print('== 引擎内逐台延时(ms): ' + ' '.join('%.1f' % ((t - tmin) * 1000) for t in trims) + ' ==', flush=True)

    # —— 自适应起播余量 ——
    # look.txt = 给音箱的起播余量(ms)。网络/负载不稳时自动抬高换稳定，
    # 连续平稳再慢慢压低，这样平时低延迟、抖的时候不掉音。
    LOOKF = os.path.join(HOOK, 'look.txt')
    LOOK = {'v': 45.0}
    # 码率是"卡顿"的第一手段：音响这类设备对码率不敏感，宁可降码率也不加延迟
    RATE = {'k': 64.0, 'pend': None}

    def _write_look(v):
        LOOK['v'] = max(30.0, min(140.0, v))
        try:
            open(LOOKF, 'w').write('%.0f' % LOOK['v'])
        except Exception:
            pass

    _write_look(45.0)

    def _look_watch():
        last_bump = 0.0
        calm = 0
        seen = 0
        while True:
            time.sleep(2.0)
            cnt = int(RATE.get('stall', 0))
            hit = cnt > seen
            seen = cnt
            if hit and time.time() - last_bump > 20.0:
                last_bump = time.time()
                calm = 0
                if RATE['k'] > 48.0:
                    # 第一手段：降码率（16k 一档）。音质几乎无损，空口时间立刻省出来
                    RATE['pend'] = max(48.0, RATE['k'] - 16.0)
                    print('  [自适应] 累计卡顿 %d 次 -> 码率降到 %.0fk' % (cnt, RATE['pend']), flush=True)
                elif LOOK['v'] < 90.0:
                    # 码率已见底还卡，才动起播余量（最后手段）
                    _write_look(LOOK['v'] + 15.0)
                    print('  [自适应] 码率已在 %gk 仍卡 -> 起播余量抬到 %.0fms' % (RATE['k'], LOOK['v']), flush=True)
            else:
                calm += 1
                if calm >= 22:      # 约 45s 没再卡，慢慢把码率加回去
                    calm = 0
                    if RATE['k'] < 96.0:
                        RATE['pend'] = min(96.0, RATE['k'] + 8.0)
                        print('  [自适应] 平稳 -> 码率恢复到 %.0fk' % RATE['pend'], flush=True)
                    elif LOOK['v'] > 45.0:
                        _write_look(LOOK['v'] - 5.0)
    lat_hist = {j: [] for j in range(4)}
    align_done = False
    last_align_idx = 0
    cur_pad = list(trims)
    # 逐台微追帧：某台偶尔晚一点点（网络抖动让它自己缓冲变深），
    # 就把它那一路丢几帧，让它立刻追回来，而不是整场差那么一丢丢。
    SKIP = [0] * 4
    SKIP_T = [0.0] * 4
    DROPS = [0] * 4
    DF = [0] * 4          # 每路累计丢掉的帧数（用于日志核对）
    LEAD_T = [0.0]        # 上次“四台整体跳帧”的时刻
    SAMP = {}             # 每台连续落后采样计数（去抖，不追着抖动跑）
    POSLOG = [0.0, 0.0]   # 位置遥测：上次有效采样时刻 / 上次打印时刻
    HICC = [0.0]          # 上次"卡顿重同步"的时刻（避免连续触发）
    HICTH = float(os.environ.get('HICTH', '0.12'))   # 判定"卡了"的门槛（秒）
    QLOG = [0.0]          # 缓冲深度提示的限流
    POSH = {}             # 每台最近的 (包号, 时刻) 样本，用来算上报速率
    BASE = {}
    epf = os.path.join(HOOK, 'ep.txt')
    try:
        os.remove(epf)
    except Exception:
        pass
    LOGQ = {'quiet': False, 't': 0.0}
    E = {'ep': 0.0}

    def vol_gap():
        try:
            return int(json.load(open(os.path.join(HOOK, 'app_ctrl.json'),
                                      encoding='utf-8-sig')).get('vol_gap', 6))
        except Exception:
            return 6

    def vol_tgt(v):
        g = vol_gap()
        return dict((j, (int(v) if j < 2 else max(0, int(v) - g))) for j in ACTIVE)

    def push_vol(v, wait=0.25):
        """设备空闲窗口里把真实音量推下去（投放期间 8899 会被彻底关掉）"""
        try:
            import volnew
        except Exception:
            return {}
        out = {}
        tg = vol_tgt(v)

        def _f(j):
            out[j] = volnew.set_vol(IPS[j], tg[j], MYIP, wait=wait)

        ths = [threading.Thread(target=_f, args=(j,), daemon=True) for j in ACTIVE]
        [t.start() for t in ths]
        t_end = time.time() + 1.60          # 总上限，不能一台一台等
        for t in ths:
            t.join(max(0.0, t_end - time.time()))
        return out

    def start_cast(delay=0.35):
        for j in ACTIVE:
            try:
                os.remove(os.path.join(HOOK, 'ready_%d.flag' % j))
            except Exception:
                pass
        ps = [None] * len(IPS)
        for j in ACTIVE:
            sf = os.path.join(HOOK, 'stop_%d.flag' % j)
            try:
                os.remove(sf)
            except Exception:
                pass
            ps[j] = (subprocess.Popen(
                [PY, '-u', 'pc_cast.py', IPS[j], MYIP, 'live',
                 '0', '-1', str(int(opt['vol'])), '0', '0.000', str(j)],
                cwd=HOOK, stdin=subprocess.PIPE,
                stdout=open('live_%d.log' % j, 'w'), stderr=subprocess.STDOUT,
                env=dict(env, STOPFLAG=sf, HBFILE=HB)))
        # 四台握手要 ~3s，这段时间并行把音量预同步掉，别白等
        def _pre():
            tg = vol_tgt(opt['vol'])
            for k in range(3):
                rv = push_vol(opt['vol'], wait=1.0)
                rb = ' '.join(str(rv.get(j, '-')) for j in ACTIVE)
                ok = all(rv.get(j) == tg[j] for j in ACTIVE)
                print('== 音量同步%s 前置 %d%% / 后置 %d%% 回读: %s =='
                      % ('' if k == 0 else '（重试%d）' % k, tg[0], tg[2], rb), flush=True)
                if ok:
                    break
                time.sleep(1.2)
        tp = threading.Thread(target=_pre, daemon=True)
        tp.start()
        t_w = time.time()
        while time.time() - t_w < 3.4:
            if sum(1 for j in ACTIVE if os.path.exists(os.path.join(HOOK, 'ready_%d.flag' % j))) == len(ACTIVE):
                break
            time.sleep(0.02)
        nrd = sum(1 for j in ACTIVE if os.path.exists(os.path.join(HOOK, 'ready_%d.flag' % j)))
        if nrd < len(ACTIVE):
            print('  [T] %d 台未就绪（设备可能还在释放旧会话），最多再等 16s 等齐，绝不在缺台时开播'
                  % (len(ACTIVE) - nrd), flush=True)
            while time.time() - t_w < 20.0:
                nrd = sum(1 for j in ACTIVE if os.path.exists(os.path.join(HOOK, 'ready_%d.flag' % j)))
                if nrd == len(ACTIVE):
                    break
                time.sleep(0.05)
        nrd = sum(1 for j in ACTIVE if os.path.exists(os.path.join(HOOK, 'ready_%d.flag' % j)))
        print('  [T] 握手+就绪等待结束 %.2fs（就绪 %d/%d）' % (time.time() - T_START, nrd, len(ACTIVE)))
        if nrd < len(ACTIVE):
            miss = ' '.join(IPS[j] for j in ACTIVE if not os.path.exists(os.path.join(HOOK, 'ready_%d.flag' % j)))
            print('!! 有音箱未就绪，放弃本次播放：%s' % miss, flush=True)
            print('   若同一台反复不就绪：它里面还卡着上一次的投屏会话（音箱主动拒绝了新会话），'
                  '把这台断电重启 10 秒即可，不用重装软件', flush=True)
            stop_cast(ps)
            return None
        e = time.time() + delay
        E['ep'] = e
        try:
            open(epf, 'w').write('%.6f' % e)
        except Exception:
            pass
        print('== 统一起播 +%.2fs ==' % (e - time.time()), flush=True)
        return ps

    def stop_cast(ps):
        # 先请求优雅退出（pc_cast 会发 TEARDOWN 释放设备会话），不行再硬杀
        for j, p in enumerate(ps):
            if p is None:
                continue
            try:
                open(os.path.join(HOOK, 'stop_%d.flag' % j), 'w').write('1')
            except Exception:
                pass
        t_end = time.time() + 4.0
        for p in ps:
            if p is None:
                continue
            while p.poll() is None and time.time() < t_end:
                time.sleep(0.02)
        for j, p in enumerate(ps):
            if p is None:
                continue
            try:
                p.stdin.close()
            except Exception:
                pass
            if p.poll() is None:
                try:
                    p.terminate()
                except Exception:
                    pass
            try:
                os.remove(os.path.join(HOOK, 'stop_%d.flag' % j))
            except Exception:
                pass
        return []

    HB = os.path.join(HOOK, 'hb_engine.txt')

    def _hb_beat():
        while True:
            try:
                open(HB, 'w').write('%.3f' % time.time())
            except Exception:
                pass
            time.sleep(0.25)

    threading.Thread(target=_hb_beat, daemon=True).start()

    procs = start_cast(max(0.3, opt['start']))
    if procs is None:
        print('!! 起播失败，退出', flush=True)
        sys.exit(2)

    # —— 自动对齐：用四台自己上报的缓冲延迟(latency)算真实错位 ——
    # 每台音箱内部缓冲深度不一样（实测 21/42/64/85ms 都有），缓冲浅的那台
    # 就会先出声。这里把各自的中位数和“最慢的那台”比，差值换算成延后量，
    # 写进 trim_auto.json，下一次点开始就自动对齐（不打断当前播放）。
    def _lat_watch():
        # 手机录音实测校准过（trim.json 带 calibrated 标记）就不再自动改写，
        # 音箱回报的 latency 抖动太大，不能盖掉声学实测值。
        try:
            if json.load(open(os.path.join(HOOK, 'trim.json'), encoding='utf-8-sig')).get('calibrated'):
                print('== 已有录音实测校准，跳过自动对齐 ==', flush=True)
                return
        except Exception:
            pass
        hist = {j: [] for j in ACTIVE}
        t_end = time.time() + 600
        done = False
        while not done and time.time() < t_end:
            time.sleep(0.5)
            for j in ACTIVE:
                try:
                    s = open(os.path.join(HOOK, 'lat_%d.txt' % j), encoding='utf-8-sig').read().split()
                    ms, ts = float(s[0]), float(s[1])
                    if time.time() - ts > 4.0:
                        continue
                    hist[j].append(ms)
                    if len(hist[j]) > 15:
                        hist[j].pop(0)
                except Exception:
                    pass
            if all(len(hist[j]) >= 8 for j in ACTIVE):
                med = {}
                span = {}
                for j in ACTIVE:
                    v = sorted(hist[j])
                    med[j] = v[len(v) // 2]
                    span[j] = v[-1] - v[0]
                # 只有四台回报都很稳（抖动 ≤42ms=2帧）才敢写对齐值；
                # Move 系列偶尔在 0~170ms 之间乱跳，那种数据不能用来调延时。
                if max(span.values()) > 42:
                    print('== 自动对齐：设备回报抖动过大 %s ms，跳过自动写入（需要手机录音精校）==' % (
                        ' '.join('%d' % span[j] for j in ACTIVE)), flush=True)
                    done = True
                    continue
                base = []
                try:
                    base = [float(x) for x in json.load(open(os.path.join(HOOK, 'trim.json'),
                                                             encoding='utf-8-sig')).get('trim_ms', [0, 0, 0, 0])]
                except Exception:
                    base = [0.0, 0.0, 0.0, 0.0]
                lmax = max(med.values())
                out = list(base)
                for j in ACTIVE:
                    out[j] = round(base[j] + (lmax - med[j]), 1)
                try:
                    json.dump({'trim_ms': out, 'auto': True,
                               'measured': {str(j): med[j] for j in ACTIVE},
                               'at': time.time()},
                              open(os.path.join(HOOK, 'trim_auto.json'), 'w'), ensure_ascii=False)
                except Exception:
                    pass
                print('== 自动对齐测量: 缓冲延迟 %s ms ==' % ' '.join('%d' % med[j] for j in ACTIVE), flush=True)
                print('== 已写入对齐延时 %s ms（最慢的 %dms 为基准），下次点开始生效 ==' % (
                    ' '.join('%.0f' % out[j] for j in ACTIVE), int(lmax)), flush=True)
                done = True

    threading.Thread(target=_lat_watch, daemon=True).start()
    # 码率自适应改在发送循环里同步判定（线程版曾因时序问题不生效，已弃用）

    # 实时音量：投放期间用“新建 8899 会话”下发（实测可行，不需断流、不重连投放）
    # 先把目标音量落到 live_vol.txt，避免 pc_cast 起来时读到上一次会话的旧值
    try:
        open(os.path.join(HOOK, 'live_vol.txt'), 'w').write(str(int(opt['vol'])))
    except Exception:
        pass
    VOLQ = [int(opt['vol'])]
    VGAP = [6]      # 后置比前置低 6 个音量点（平板：前置组合 28 / 后置组合 22）
    try:
        _c0 = json.load(open(os.path.join(HOOK, 'app_ctrl.json'), encoding='utf-8-sig'))
        if 'vol_gap' in _c0:
            VGAP[0] = int(_c0['vol_gap'])
    except Exception:
        pass
    VSENT = {}

    def vol_worker():
        import volnew
        while True:
            v = VOLQ[0]
            tgt = dict((j, (v if j < 2 else max(0, v - VGAP[0]))) for j in range(4))
            if any(tgt[j] != VSENT.get(j, -1) for j in ACTIVE):
                ok_all = False
                for att in range(3):
                    res = {}

                    def one(j, res=res):
                        try:
                            res[j] = volnew.set_vol(IPS[j], tgt[j], MYIP)
                        except Exception:
                            res[j] = None

                    th = [threading.Thread(target=one, args=(j,)) for j in ACTIVE]
                    [t.start() for t in th]
                    [t.join(2.0) for t in th]
                    rb = ' '.join(str(res.get(j, '-')) for j in ACTIVE)
                    ok_all = all(res.get(j) == tgt[j] for j in ACTIVE)
                    print('  [音量] 前置 %d%% / 后置 %d%% 回读 %s%s'
                          % (v, tgt[2], rb, '' if ok_all else '（第 %d 次未对齐，重试）' % (att + 1)), flush=True)
                    if ok_all:
                        for j in ACTIVE:
                            VSENT[j] = tgt[j]
                        break
                    time.sleep(0.8)
            time.sleep(0.15)
    threading.Thread(target=vol_worker, daemon=True).start()

    N = len(IPS)
    encs = [Enc(int(RATE['k']), 2 if PAIR else 1) for _ in range(N)]
    packs = [Packer() for _ in range(N)]
    SENT = [0] * N
    vprocs = []
    rd = int(SR * opt['rdelay'] / 1000.0)
    dl = Delay(rd) if rd > 0 else None
    G = [g_front, g_rear]
    # 每台一条独立的电平校准（像功放的各声道电平），默认 0 dB
    GC = [1.0] * N
    try:
        sg = json.load(open(os.path.join(HOOK, 'spk_gain.json'), encoding='utf-8-sig'))
        GC = [db2lin(float(v)) for v in sg.get('db', [0] * N)]
        print('== 各台电平校准(dB): %s ==' % ' '.join('@%+.1f' % float(v) for v in sg.get('db', [0] * N)))
    except Exception:
        pass
    for j in ACTIVE:
        if 'g%d' % j in opt:
            GC[j] = db2lin(opt['g%d' % j])
    ctrl_path = os.path.join(HOOK, 'app_ctrl.json')
    vol_path = os.path.join(HOOK, 'live_vol.txt')
    try:
        open(vol_path, 'w').write(str(int(opt['vol'])))
    except Exception:
        pass
    try:
        ctrl_mtime = os.stat(ctrl_path).st_mtime   # 起播时不要回放上一次会话残留的旧值
    except Exception:
        ctrl_mtime = 0.0
    last_ctrl = 0.0
    RE_T = [0.0]
    RL_T = [time.time()]
    RG = {'why': ''}
    dV = [int(opt['vol'])]
    acc = np.zeros((4, 0))
    idx = 0
    k = 0
    sent0 = None
    muted_now = False
    silent_n = 0
    drop_n = 0
    drop_t0 = 0.0
    SKEW = [0.0]      # 发送提前量：消化积压用，绝不丢音频
    FADEIN = [0]      # 硬丢后的淡入采样数（防爆音）
    HOLD = [None]     # 上一块有效音频（采集断流时顶替）
    HCONS = [0]       # 连续全零块计数
    HOLDS = [0]       # 累计补帧次数
    HLOG = [0.0]
    WMAX = [0.0, 0]      # 单台写管道最长阻塞 & 是哪一台
    LMAX = [0.0]         # 单次循环最长耗时
    TAP = {'w': None, 'n': 0, 't0': 0.0}
    mute_f = os.path.join(HOOK, 'mute.flag')
    lvl_acc = 0.0
    lvl_n = 0
    TM = {'loop': 0.0, 'wait': 0.0, 'send': 0.0, 'sleep': 0.0, 'n': 0}
    t_loop0 = time.perf_counter()
    print('== 等待起播时刻 ==')
    while k < nblk:
        # 停止 = 拆会话（不再有"链路保持"）：点停止就把四台会话干净地释放掉，
        # 下次点开始重新握手。这样音箱侧不会残留旧会话，播放就是原来那种流畅感。
        if os.path.exists(mute_f):
            try:
                os.remove(mute_f)
            except Exception:
                pass
            print('== 收到停止：释放四台会话并退出 ==', flush=True)
            procs[:] = stop_cast(procs)
            break
        if RATE['pend'] is not None:
            # 换码率：重建编码器（只在卡顿时发生，代价是一帧的空隙，换回整段流畅）
            try:
                RATE['k'] = float(RATE['pend'])
                RATE['pend'] = None
                for j in ACTIVE:
                    encs[j] = Enc(int(RATE['k']), 2 if PAIR else 1)
                print('  [自适应] 编码器已切到 %.0fk 单路' % RATE['k'], flush=True)
            except Exception as ex:
                print('  [自适应] 切码率失败 %r' % ex, flush=True)
                RATE['pend'] = None
        blk = q.popleft() if q else None
        if blk is None and sent0 is not None:
            _tw = time.perf_counter()
            # 回环采集的块长短会有抖动：这一拍还没到就等一小会儿再取，
            # 不能一取不到就补零——那样等于在音频里插空洞，听起来就是卡顿。
            dl0 = sent0 + idx * FRAME_DT
            while not q and time.perf_counter() < dl0 + 0.002:
                time.sleep(0.001)
            TM['wait'] += time.perf_counter() - _tw
            blk = q.popleft() if q else None
        if blk is None:
            if mode == 'loop':
                # 音源暂时没有数据（暂停 / 静音 / 换曲）也必须按节拍继续发，
                # 否则调度落后会让发送进程卡死。
                blk = np.zeros((4, FRAME), dtype=np.float32)
                silent_n += 1
                if not muted_now and silent_n >= 40:
                    muted_now = True
                    print('== 音源静音：继续按节拍发送 ==', flush=True)
            else:
                break
        else:
            silent_n = 0
            if muted_now:
                muted_now = False
                print('== 音源恢复：接回实时音频 ==', flush=True)
            # 积压不再靠"丢音频"消化：丢一帧就是 21ms 内容凭空消失，听感正是"少了几帧"。
            # 改成把发送时刻往前挪（每帧 1.5ms，上限 45ms），几帧内把队列抽干，
            # 一个采样都不丢，延迟也不会越积越大。
            if len(q) >= 2:
                SKEW[0] = min(SKEW[0] + 0.0015, 0.045)
            elif not q:
                SKEW[0] = max(SKEW[0] - 0.0010, 0.0)
            # 只有真堆到 8 帧以上（>170ms，系统级卡顿）才硬丢，并做一段淡入防爆音
            if len(q) > 8:
                _drop = 0
                while len(q) > 1:
                    q.popleft()
                    _drop += 1
                FADEIN[0] = max(1, FRAME // 48)
                drop_n += _drop
                if time.time() - drop_t0 > 2.0:
                    drop_t0 = time.time()
                    print('  [追帧] 硬丢积压 %d 帧（>170ms）；累计 %d 帧' % (_drop, drop_n), flush=True)
            # 采集侧偶尔整块全是 0（回环欠载），照发就是一次顿感：用上一块顶替这 21ms，
            # 连续 3 块（64ms）以上才认作真静音，避免卡住不动。
            if float(np.abs(blk).max()) < 1e-7:
                HCONS[0] += 1
                if HOLD[0] is not None and HCONS[0] <= 3:
                    blk = HOLD[0]
                    HOLDS[0] += 1
            else:
                HCONS[0] = 0
                HOLD[0] = blk
        if 'm' not in E:
            # auto：源是原生四声道就 4.0，只有立体声就自动补全到四台
            E['m'] = MODE if MODE != 'auto' else ('4.0' if blk.shape[0] >= 4 else 'stereo_all')
            print('== 播放模式 %s（源 %d 声道）==' % (E['m'], blk.shape[0]), flush=True)
        if sent0 is None:
            ep = E['ep']
            print('  [dbg] 首块就绪, 等 %.2fs' % (ep - opt['lead'] * FRAME_DT - time.time()))
            t0 = ep - opt['lead'] * FRAME_DT
            while time.time() < t0:
                time.sleep(0.002)
            if mode == 'loop':
                # 连接/对齐期间采集到的帧全部作废，连当前这帧一起丢；
                # 不保留预缓冲，下一帧直接就是“现在”的声音。
                dropped = 1
                while q:
                    q.popleft()
                    dropped += 1
                sent0 = time.perf_counter()
                print('  [dbg] 丢弃连接期音频 %d 帧（不保留预缓冲），开始推送' % dropped, flush=True)
                continue
            sent0 = time.perf_counter()
            print('  [dbg] 开始推送')
        if time.time() - last_ctrl > 0.2:
            # 日志看门狗：长会话只保留事件行，避免日志把盘写满、也少占 IO
            if not LOGQ['quiet'] and time.time() - LOGQ['t'] > 30.0:
                LOGQ['t'] = time.time()
                try:
                    _sz = os.path.getsize(os.path.join(HOOK, 'abr.log'))
                    if _sz > 24 * 1024 * 1024:
                        LOGQ['quiet'] = True
                        print('== 日志已超过 24MB，暂停周期性日志（事件照常输出），长期播放不再增长 ==', flush=True)
                except Exception:
                    pass
            last_ctrl = time.time()
            if os.path.exists(os.path.join(HOOK, 'stopall.flag')):
                try:
                    os.remove(os.path.join(HOOK, 'stopall.flag'))
                except Exception:
                    pass
                print('== 收到停止指令，优雅释放四台会话 ==', flush=True)
                procs[:] = stop_cast(procs)
                break
            try:
                mt = os.stat(ctrl_path).st_mtime
                if mt != ctrl_mtime:
                    ctrl_mtime = mt
                    c = json.load(open(ctrl_path, encoding='utf-8-sig'))
                    G[0] = db2lin(float(c.get('front', opt['front']))) * g_master
                    G[1] = db2lin(float(c.get('rear', opt['rear']))) * g_master
                    for j in ACTIVE:
                        if 'g%d' % j in c:
                            GC[j] = db2lin(float(c['g%d' % j]))
                    v = int(c.get('vol', opt['vol']))
                    open(vol_path, 'w').write(str(v))
                    fr2 = float(c.get('front', opt['front']))
                    re2 = float(c.get('rear', opt['rear']))
                    print('  [控制] 音量 %d  前置 %+.1fdB  后置 %+.1fdB' % (v, fr2, re2))
                    if abs(fr2 - re2) > 0.3:
                        print('  [控制] !! 前后置增益不一致（差 %+.1fdB）：后置四台会比前置明显小声，'
                              '要四台一样就把「后置增益」拉回 0' % (re2 - fr2), flush=True)
                    if v != dV[0]:
                        dV[0] = v
                        VOLQ[0] = v
            except Exception:
                pass
            # 发送进程卡一下只丢掉卡住的那点数据，绝不拆会话重连：
            # 重连要几秒到几十秒，期间只有一台能出声，用户会以为音箱掉线。
            stalls = [j for j in ACTIVE if os.path.exists(os.path.join(HOOK, 'stall_%d.flag' % j))]
            if stalls:
                RATE['stall'] = RATE.get('stall', 0) + len(stalls)
                RATE['stall_t'] = time.time()
                # 码率固定不再动态调整：中途重建编码器会在各条流里留下长度不一的空隙，
                # 四台的空隙时刻还不一样，听起来就是"各上各的"。宁可丢帧，也不动码率。
                for j in range(4):
                    try:
                        os.remove(os.path.join(HOOK, 'stall_%d.flag' % j))
                    except Exception:
                        pass
                # 卡顿补刀曾经按设备自报缓冲给单台丢帧，实测一次卡顿后四台各被丢 30~50 帧
                # （0.6~1 秒），前后置直接被甩开——用户听到的"后置明显对不上"就是它造成的。
                # 现在四路一律同帧同发，卡顿只做"整体重同步"（见 [重同步]），不再按台丢帧。
                if time.time() - RE_T[0] > 30.0:
                    RE_T[0] = time.time()
                    print('  [链路] 设备 %s 出现卡缓冲迹象，保持四路同发，不做单台丢帧' % stalls, flush=True)
            if os.path.exists(os.path.join(HOOK, 'recast.flag')):
                try:
                    os.remove(os.path.join(HOOK, 'recast.flag'))
                except Exception:
                    pass
                RG['why'] = '手动重新对齐'
            if REALIGN_MIN > 0 and time.time() - RL_T[0] > REALIGN_MIN * 60.0:
                RG['why'] = '定时重对齐（每 %.0f 分钟）' % REALIGN_MIN
            if RG['why'] and time.time() - RE_T[0] > 8.0:
                print('  [对齐] %s —— 四台一起重来（约 3 秒空档）' % RG['why'], flush=True)
                RG['why'] = ''
                RE_T[0] = time.time()
                RL_T[0] = time.time()
                for j in range(4):
                    try:
                        os.remove(os.path.join(HOOK, 'stall_%d.flag' % j))
                    except Exception:
                        pass
                procs[:] = stop_cast(procs)
                time.sleep(2.0)
                newp = start_cast(0.3)
                if newp is None:
                    print('!! 重新对齐失败：有音箱未就绪，退出播放（请等 10 秒再点开始）', flush=True)
                    sys.exit(2)
                procs[:] = newp
                while q:
                    q.popleft()
                acc = np.zeros((4, 0))
                idx = 0
                sent0 = None
                align_done = False
                lat_hist = {j: [] for j in range(4)}
                last_align_idx = 0
                cur_pad = list(trims)
                for j in range(4):
                    SKIP[j] = 0
                    SKIP_T[j] = 0.0
                    DROPS[j] = 0
                    DF[j] = 0
                BASE.clear()
                continue
        lvl_acc += float(np.sqrt((blk ** 2).mean()))
        lvl_n += 1
        if lvl_n >= 96:
            db = 20 * np.log10(max(lvl_acc / lvl_n, 1e-9))
            print('  [电平] 源 %.1f dBFS' % db)
            lvl_acc = 0.0
            lvl_n = 0
        acc = np.concatenate([acc, make_quad(blk, G, dl, E.get('m'))], axis=1)
        if idx == 0:
            print('  [dbg] acc %s' % (acc.shape,))
        while acc.shape[1] >= FRAME:
            chunk = acc[:, :FRAME]
            acc = acc[:, FRAME:]
            # —— 长跑漂移的对策：安静段统一"排空重锚" ——
            # 四台晶振各不相同，跑两三分钟就会各自差几毫秒到几十毫秒；
            # 没有设备侧反馈就无法闭环测出谁慢，只能定期把四台一起饿一下：
            # 断供 260ms → 四台缓冲同时吐空 → 恢复时一起从新数据开始，天然回到同一基准。
            # 只在源电平低于 -48dBFS 的瞬间做，所以听不出来（真实缺内容的地方不给它机会）。
            if ANCH > 0:
                if STA[0] > 0:
                    STA[0] -= 1
                    idx += 1
                    continue
                if time.perf_counter() - ANC[0] > ANCH:
                    if float(np.sqrt((chunk ** 2).mean())) < 0.004:
                        ANC[1] += 1
                    else:
                        ANC[1] = 0
                    if ANC[1] >= 2:
                        ANC[0] = time.perf_counter()
                        ANC[1] = 0
                        STA[0] = max(2, int(opt['anchor_gap'] * SR / FRAME))
                        print('  [重锚] 安静段统一断供 %dms，四台回同一基准（每 %.0fs 一次）'
                              % (int(opt['anchor_gap'] * 1000), ANCH), flush=True)
            # —— 电脑卡顿后的自救 ——
            # 卡一下之后如果照常"猛发一串"把欠的时间补回来，四台的缓冲会被同时灌深，
            # 谁被灌得多谁就永久落后一截（听感就是后置一直差一点、暂停时多一截尾音）。
            # 正确做法：把欠的时间直接丢掉，四台一起断粮，等它们都排空后再从同一点重建。
            _late = (time.perf_counter() - (sent0 + idx * FRAME_DT - SKEW[0])) if sent0 is not None else 0.0
            if _late > HICTH and time.perf_counter() - HICC[0] > 3.0:
                HICC[0] = time.perf_counter()
                if acc.shape[1]:
                    acc = acc[:, :0]
                while q:
                    q.popleft()
                print('  [重同步] 电脑卡了 %dms → 四台一起重建会话（丢帧排空做不到四台一致）'
                      % int(_late * 1000), flush=True)
                RG['why'] = '卡顿后重建（%dms）' % int(_late * 1000)
            # 探针：等真的有声音了再跳，免得跳到静音段里什么都听不出来
            if JMP[0] > 0 and not JMP[2] and idx >= JMP[1]:
                if float(np.sqrt((chunk ** 2).mean())) > 0.008:
                    JMP[3] += 1
                if JMP[3] >= 140:      # 连续 ~3 秒有声
                    JMP[2] = True
                    PTSB[0] += int(JMP[0] * 90000)
                    print('  [探针] 有声 3s，时间戳前跳 %.1fs（设备若按时间戳播出会静音这么久）' % JMP[0], flush=True)
            pts = (PTSB[0] + idx * int(round(FRAME * 90000.0 / SR))) & 0xFFFFFFFF
            if os.path.exists(os.path.join(HOOK, 'tap.flag')):
                try:
                    if TAP['w'] is None:
                        import wave as _wv
                        TAP['w'] = _wv.open(os.path.join(HOOK, 'tap_out.wav'), 'wb')
                        TAP['w'].setnchannels(chunk.shape[0])
                        TAP['w'].setsampwidth(2)
                        TAP['w'].setframerate(SR)
                        TAP['t0'] = time.time()
                        print('  [tap] 开始录制送出音频 -> tap_out.wav（%d 声道）' % chunk.shape[0], flush=True)
                    TAP['w'].writeframes((np.clip(chunk, -1, 1).T * 32767).astype('<i2').tobytes())
                    TAP['n'] += 1
                    if time.time() - TAP['t0'] > 90:
                        TAP['w'].close(); TAP['w'] = None
                        print('  [tap] 录满 90s，已停止（tap_out.wav）', flush=True)
                except Exception as _ex:
                    print('  [tap] 失败 %r' % _ex, flush=True)
                    TAP['w'] = None
            if FADEIN[0]:
                _nn = min(FADEIN[0], chunk.shape[1])
                chunk = chunk.copy()
                chunk[:, :_nn] *= np.linspace(0.0, 1.0, _nn, dtype=np.float32)
                FADEIN[0] = 0
            _ts = time.perf_counter()
            for j in ACTIVE:
                if SKIP[j] > 0:
                    # 这一路比其它台晚了一点：本帧不发，时间戳照常往前走，
                    # 设备播放点就被“推”回正确位置（丢的是落后那几帧，不是好帧）
                    SKIP[j] -= 1
                    continue
                if PAIR:
                    _a, _b = PAIR_CH[j]
                    ch = np.stack([chunk[_a], chunk[_b]], axis=0)
                else:
                    ch = chunk[ROLES[j]]
                    if XHPF > 0 and j >= 2:
                        _hp = XH.get(j)
                        if _hp is None:
                            _hp = XH[j] = (BQ(XHPF), BQ(XHPF))     # 两级串联 = 24dB/oct
                        ch = _hp[1].go(_hp[0].go(ch))
                if DLY[j] is not None:
                    ch = DLY[j].go(ch)
                if GC[j] != 1.0:
                    ch = ch * GC[j]
                data = b''.join(packs[j].pack(f, pts) for f in encs[j].encode(ch))
                if not data:
                    continue
                _tw0 = time.perf_counter()
                try:
                    if idx == 0:
                        print('  [dbg] 写 ch%d %d 字节' % (j, len(data)))
                    procs[j].stdin.write(struct.pack('>I', len(data)) + data)
                    procs[j].stdin.flush()
                    SENT[j] += 1
                except Exception:
                    pass
                _dw = time.perf_counter() - _tw0
                if _dw > WMAX[0]:
                    WMAX[0] = _dw
                    WMAX[1] = j
            idx += 1
            # —— 每会话一次对齐（不许反复调！）——
            # 上一版每 4s 重算一次，每次重设 Delay 都会把缓冲清零 → 听感就是
            # "错开一下又恢复、再错开再恢复"。改成：起播 5s 缓冲稳定后只测一次、
            # 只垫一次，之后整场锁死不再动。
            if not align_done:
                for j in ACTIVE:
                    try:
                        s = open(os.path.join(HOOK, 'lat_%d.txt' % j), encoding='utf-8-sig').read().split()
                        ms, ts = float(s[0]), float(s[1])
                        if time.time() - ts < 1.5:
                            lat_hist[j].append(ms)
                            lat_hist[j] = lat_hist[j][-60:]
                    except Exception:
                        pass
                if idx >= 300 and all(len(lat_hist[j]) >= 6 for j in ACTIVE):
                    med = {j: sorted(lat_hist[j])[len(lat_hist[j]) // 2] for j in ACTIVE}
                    lmax = max(med.values())
                    # 不再按自报缓冲给单台加垫：那是各台自己的稳态深度（前置报 213ms、后置恒 0），
                    # 按它加垫会把前置/后置的组间关系搞乱。延时就固定用 trim，四台数据完全一样。
                    for j in ACTIVE:
                        cur_pad[j] = trims[j]
                    align_done = True
                    print('== 本会话对齐(锁定): 自报缓冲 %s ms -> 总延时 %s ms ==' % (
                        ' '.join('%d' % med[j] for j in ACTIVE),
                        ' '.join('%.0f' % (cur_pad[j] * 1000) for j in ACTIVE)), flush=True)
            # —— 全组统一时间轴核对（不再各台各自磨帧）——
            # 以“最快那台”为全组基准：谁比它慢，就一次性跳过慢的那几帧，
            # 直接接到和大家同一帧上。逐帧丢一点点只会让它始终吊在后面，越丢越乱。
            if align_done and idx % 24 == 0:
                cur = {}
                for j in ACTIVE:
                    try:
                        s = open(os.path.join(HOOK, 'lat_%d.txt' % j), encoding='utf-8-sig').read().split()
                        ms, ts = float(s[0]), float(s[1])
                        if time.time() - ts < 2.0:
                            lat_hist[j].append(ms)
                            lat_hist[j] = lat_hist[j][-40:]
                    except Exception:
                        pass
                    if lat_hist[j]:
                        tail = sorted(lat_hist[j][-8:])
                        cur[j] = tail[len(tail) // 2]
                # —— 真实播放位置（设备回报的 rtpPacketNum）——
                # 自报 latency 会常年是 0，靠它检不出"后置其实落后"；包号是播到第几帧的真值，
                # 四台同一时刻的包号差 × 21.33ms 就是真实错位，跟能不能收到 latency 无关。
                poff = {}
                _now = time.time()
                _pv = {}
                for j in ACTIVE:
                    try:
                        s = open(os.path.join(HOOK, 'pos_%d.txt' % j), encoding='utf-8-sig').read().split()
                        pk, ts = int(s[0]), float(s[1])
                        if _now - ts < 2.0:
                            _pv[j] = (pk, ts)
                    except Exception:
                        pass
                if len(_pv) == len(ACTIVE):
                    _tref = max(t for _, t in _pv.values())
                    _proj = dict((j, pk + 46.875 * (_tref - t)) for j, (pk, t) in _pv.items())
                    _mx = max(_proj.values())
                    for j in _proj:
                        poff[j] = (_mx - _proj[j]) * 21.3333
                    for j in ACTIVE:
                        if j in _pv:
                            POSH.setdefault(j, []).append(_pv[j])
                            POSH[j] = POSH[j][-8:]
                    POSLOG[0] = _now
                    if _now - POSLOG[1] > 30.0:
                        POSLOG[1] = _now
                        _rt = []
                        for j in ACTIVE:
                            _h = POSH.get(j) or []
                            if len(_h) >= 3 and _h[-1][1] - _h[0][1] > 1.0:
                                _rt.append('%.2f' % ((_h[-1][0] - _h[0][0]) / (_h[-1][1] - _h[0][1])))
                            else:
                                _rt.append('-')
                        print('  [位置] 实时错位 ch0..ch3: %s ms（正=落后） 速率 %s 包/秒'
                              % (' / '.join('%+.0f' % poff.get(j, 0.0) for j in ACTIVE),
                                 '/'.join(_rt)), flush=True)
                if len(cur) == len(ACTIVE):
                    # 自报延迟只记录，不再据此丢帧：
                    # 那是各台自己的"稳态缓冲深度"，按它丢帧会正反馈放大错位（实测 ch1 被连跳 320ms）。
                    # 四路必须永远发一模一样的数据，错位只能靠"起播一次对齐 + 卡顿后一起排空"来处理。
                    if 'base' not in BASE:
                        BASE['base'] = dict(cur)
                        print('  [核对] 各台自报缓冲基线：%s ms（仅记录，不据此丢帧）'
                              % ' / '.join('%d' % cur[j] for j in ACTIVE), flush=True)
                    for j in ACTIVE:
                        if cur[j] - BASE['base'][j] >= 60 and time.time() - QLOG[0] > 30.0:
                            QLOG[0] = time.time()
                            print('  [提示] ch%d 自报缓冲比开场深了 %dms（%d→%d）；只记录，不丢帧，避免越修越偏'
                                  % (j, int(cur[j] - BASE['base'][j]), int(BASE['base'][j]), int(cur[j])),
                                  flush=True)
            TM['send'] += time.perf_counter() - _ts
            TM['n'] += 1
            if (idx == 1 or idx % 500 == 0) and not LOGQ['quiet']:
                print('  [发包] ch0..ch3: %d %d %d %d  [送出电平dBFS] %s  [节拍] 循环%.1fms 等数据%.1fms 编码发送%.1fms 睡%.1fms 队列%d' % (
                    tuple(SENT[:4]) + (' '.join('%.0f' % (20 * math.log10(max(float(np.sqrt((chunk[ROLES[j]] ** 2).mean())), 1e-9))) for j in range(4)),
                                     TM['loop'] / max(1, TM['n']) * 1000, TM['wait'] / max(1, TM['n']) * 1000,
                                     TM['send'] / max(1, TM['n']) * 1000, TM['sleep'] / max(1, TM['n']) * 1000, len(q))))
                if LMAX[0] > 0.030 or WMAX[0] > 0.010:
                    print('  [抖动] 最长循环 %.0fms | 最长等管道 %.0fms（ch%d）| 补帧 %d'
                          % (LMAX[0] * 1000, WMAX[0] * 1000, WMAX[1], HOLDS[0]), flush=True)
                LMAX[0] = 0.0
                WMAX[0] = 0.0
                print('  [速率] idx=%d 运行%.1fs 平均%.1f fps（目标%.1f）' % (idx, time.perf_counter() - sent0, idx / max(0.001, time.perf_counter() - sent0), 1000.0 / (FRAME * 1000.0 / SR)))
                TM.update(loop=0.0, wait=0.0, send=0.0, sleep=0.0, n=0)
            if HOLDS[0] and time.time() - HLOG[0] > 5.0 and not LOGQ['quiet']:
                HLOG[0] = time.time()
                print('  [补帧] 采集瞬时断流 %d 次，已用上一块顶替（节奏不中断）' % HOLDS[0], flush=True)
            # —— 四台数据一致性自检：电平、数字增益、码率、音量必须逐台相同 ——
            if idx % 1000 == 0 and all(len(lat_hist[j]) for j in ACTIVE) and not LOGQ['quiet']:
                lv = [float(np.sqrt((chunk[ROLES[j]] ** 2).mean())) for j in ACTIVE]
                dbv = [20 * math.log10(max(v, 1e-9)) for v in lv]
                print('  [一致性] 数字电平 %s 最大差 %.2fdB | 增益 %s | 码率 %dk×%d | 音量 %d%%'
                      % ('/'.join('%.1f' % x for x in dbv), max(dbv) - min(dbv),
                         '/'.join('%.1f' % (20 * math.log10(GC[j])) if GC[j] > 0 else '-inf' for j in ACTIVE),
                         int(RATE['k']), len(ACTIVE), int(VOLQ[0])), flush=True)
        due = sent0 + idx * FRAME_DT - SKEW[0]
        d = due - time.perf_counter()
        _tsl = time.perf_counter()
        if d > 0.005:
            time.sleep(d - 0.004)
        TM['sleep'] += time.perf_counter() - _tsl
        _lp = time.perf_counter() - t_loop0
        TM['loop'] += _lp
        if _lp > LMAX[0]:
            LMAX[0] = _lp
        t_loop0 = time.perf_counter()

    print('== 输入结束, 共 %d 帧 ==' % idx, flush=True)
    if idx == 0:
        print('!! 没有采集到任何音频：回环设备不可用、被占用，或音源没有声音；请检查“回环设备名”后重试', flush=True)
    time.sleep(1.2)
    for p in procs:
        if p is None:
            continue
        try:
            p.stdin.close()
        except Exception:
            pass
        p.terminate()
    for p in vprocs:
        try:
            p.terminate()
        except Exception:
            pass
    if idx == 0:
        sys.exit(2)


def _pid_alive(pid):
    """进程还活着吗（Windows 下 os.kill(pid,0) 会真的杀人，不能用）"""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x00100000, False, int(pid))     # SYNCHRONIZE
        if not h:
            return False
        r = k.WaitForSingleObject(h, 0)
        k.CloseHandle(h)
        return r == 0x102                                  # WAIT_TIMEOUT = 还在跑
    except Exception:
        return False


if __name__ == '__main__':
    # —— 单实例锁 ——
    # 两套引擎同时跑 = 每台音箱被开两个会话，互相踢，听感就是"卡死 + 对不上"。
    _pf = os.path.join(HOOK, 'engine.pid')
    try:
        _old = int(open(_pf, encoding='utf-8-sig').read().strip())
    except Exception:
        _old = 0
    if _old and _old != os.getpid() and _pid_alive(_old):
        print('!! 已有一个引擎在跑（PID %d），本次不重复启动。'
              '先停止播放（或清掉 %s）再试。' % (_old, _pf), flush=True)
        sys.exit(0)
    try:
        open(_pf, 'w').write(str(os.getpid()))
    except Exception:
        pass
    main()

