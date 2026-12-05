# 生成自定义内容的 WFD 推流文件：正弦波 -> WAV -> AAC(ADTS) -> MPEG-TS -> RTP(interleaved)
# 用法: python mkstream.py <输出.rtp> <频率Hz> <秒数> [振幅0-1]
import sys, struct, wave, os
import numpy as np
from fractions import Fraction
import av

SR = 48000
PID_PAT, PID_PMT, PID_PCR, PID_ES = 0x0000, 0x0100, 0x1000, 0x1100


def crc32_mpeg2(data):
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= b << 24
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) if crc & 0x80000000 else (crc << 1)
            crc &= 0xFFFFFFFF
    return crc


def gen_wav(path, freq, dur, amp):
    t = np.arange(int(SR * dur)) / SR
    s = np.sin(2 * np.pi * freq * t)
    # 2 秒一个"哒"的节奏：每 2 秒响 1.2 秒，方便听出周期与同步
    gate = ((t % 2.0) < 1.2).astype(np.float64)
    # 10ms 淡入淡出，避免爆音
    n = int(SR * 0.01)
    env = np.ones_like(s)
    for i in range(len(s)):
        pass
    s = (amp * s * gate * 32767).astype(np.int16)
    s[:n] = (s[:n] * np.linspace(0, 1, n)).astype(np.int16)
    with wave.open(path, 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(s.tobytes())


def encode_adts(wav_path, aac_path, kbps=96):
    with wave.open(wav_path, 'rb') as w:
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    # 补到 1024 的整数倍
    pad = (-len(pcm)) % 1024
    if pad:
        pcm = np.concatenate([pcm, np.zeros(pad, dtype=np.int16)])
    with av.open(aac_path, 'w', format='adts') as cout:
        st = cout.add_stream('aac', rate=SR)
        st.bit_rate = kbps * 1000
        st.layout = 'mono'
        for i in range(0, len(pcm), 1024):
            a = (pcm[i:i+1024].astype(np.float32) / 32768.0).reshape(1, -1)
            fr = av.AudioFrame.from_ndarray(a, format='fltp', layout='mono')
            fr.sample_rate = SR
            fr.pts = i
            fr.time_base = Fraction(1, SR)
            for pkt in st.encode(fr):
                cout.mux(pkt)
        for pkt in st.encode(None):
            cout.mux(pkt)


def parse_adts(path):
    # 用 PyAV 的 demuxer 直接取包（每个包已含完整 ADTS 头），比手工按帧长遍历可靠
    frames = []
    with av.open(path) as c:
        st = c.streams.audio[0]
        for p in c.demux(st):
            if p.size:
                frames.append(bytes(p))
    return frames


def psi_block(pid, section):
    blk = bytearray(188)
    blk[0] = 0x47
    blk[1] = 0x40 | (pid >> 8)
    blk[2] = pid & 0xFF
    blk[3] = 0x10
    blk[4] = 0x00
    body = bytes(section) + struct.pack('>I', crc32_mpeg2(bytes(section)))
    blk[5:5+len(body)] = body
    for k in range(5+len(body), 188):
        blk[k] = 0xFF
    return bytes(blk)


pat_sec = (b'\x00' + struct.pack('>H', 0xB000 | 13) + struct.pack('>H', 1) +
           b'\xC1\x00\x00' + struct.pack('>H', 1) + struct.pack('>H', 0xE000 | PID_PMT))
pmt_sec = (b'\x02' + struct.pack('>H', 0xB000 | 18) + struct.pack('>H', 1) +
           b'\xC1\x00\x00' + struct.pack('>H', 0xE000 | PID_PCR) + b'\xF0\x00' +
           b'\x0F' + struct.pack('>H', 0xE000 | PID_ES) + b'\xF0\x00')
PAT = psi_block(PID_PAT, pat_sec)
PMT = psi_block(PID_PMT, pmt_sec)


def ts_packets_for_pes(pid, cc, pes):
    out, first, rest = [], True, pes
    while rest:
        capacity = 184
        chunk, rest = rest[:capacity], rest[capacity:]
        blk = bytearray(188)
        blk[0] = 0x47
        blk[2] = pid & 0xFF
        if first:
            blk[1] = 0x40 | (pid >> 8)
            blk[3] = (0x1 << 4) | cc
            blk[4:4+len(chunk)] = chunk
            first = False
        else:
            if len(chunk) < capacity:
                afl = 183 - len(chunk)
                blk[1] = (pid >> 8)
                blk[3] = (0x3 << 4) | cc
                blk[4] = afl
                if afl >= 1:
                    blk[5] = 0x00
                    for k in range(6, 5+afl):
                        blk[k] = 0xFF
                blk[188-len(chunk):] = chunk
            else:
                blk[1] = (pid >> 8)
                blk[3] = (0x1 << 4) | cc
                blk[4:188] = chunk
        cc = (cc + 1) & 0xF
        out.append(bytes(blk))
    return out, cc


def pcr_block(cc, base):
    blk = bytearray(188)
    blk[0] = 0x47
    blk[1] = PID_PCR >> 8
    blk[2] = PID_PCR & 0xFF
    blk[3] = (0x2 << 4) | cc
    blk[4] = 183
    blk[5] = 0x10
    blk[6] = (base >> 25) & 0xFF
    blk[7] = (base >> 17) & 0xFF
    blk[8] = (base >> 9) & 0xFF
    blk[9] = (base >> 1) & 0xFF
    blk[10] = ((base & 1) << 7) | 0x7E
    blk[11] = 0
    for k in range(12, 188):
        blk[k] = 0xFF
    return bytes(blk)


def pts_bytes(pts):
    pts &= (1 << 33) - 1
    return bytes(((0x2 << 4) | (((pts >> 30) & 0x7) << 1) | 1,
                  (pts >> 22) & 0xFF,
                  (((pts >> 15) & 0x7F) << 1) | 1,
                  (pts >> 7) & 0xFF,
                  ((pts & 0x7F) << 1) | 1))


def frames_to_rtp(frames, dst, seed=0x1000):
    out = bytearray()
    seq = 0
    cc_es = cc_pcr = 0
    for i, fr in enumerate(frames):
        pts = seed + i * 1920
        hdr = b'\x00\x00\x01\xC0' + struct.pack('>H', 0) + b'\x80\x80\x05' + pts_bytes(pts)
        pes = hdr + fr
        pes = pes[:4] + struct.pack('>H', len(pes) - 6) + pes[6:]
        blocks, cc_es = ts_packets_for_pes(PID_ES, cc_es, pes)
        if i % 6 == 0:
            blocks = [PAT, PMT, pcr_block(cc_pcr, pts)] + blocks
            cc_pcr = (cc_pcr + 1) & 0xF
        rtp = bytes((0x80, 0xA1)) + struct.pack('>H', seq & 0xFFFF) + \
              struct.pack('>I', pts) + struct.pack('>I', 0xDEADBEEF) + b''.join(blocks)
        seq += 1
        out += bytes((0x24, 0x00)) + struct.pack('>H', len(rtp)) + rtp
    open(dst, 'wb').write(bytes(out))
    return len(frames)


if __name__ == '__main__':
    dst = sys.argv[1] if len(sys.argv) > 1 else 'tone.rtp'
    freq = float(sys.argv[2]) if len(sys.argv) > 2 else 440.0
    dur = float(sys.argv[3]) if len(sys.argv) > 3 else 30.0
    amp = float(sys.argv[4]) if len(sys.argv) > 4 else 0.35

    wav = os.path.splitext(dst)[0] + '.wav'
    aac = os.path.splitext(dst)[0] + '.aac'
    gen_wav(wav, freq, dur, amp)
    encode_adts(wav, aac)
    frames = parse_adts(aac)
    n = frames_to_rtp(frames, dst)
    print('OK %s: %d 帧 (%.1fs), %.2f MB, 码率约 %d kbps'
          % (dst, n, n*1024/SR, os.path.getsize(dst)/1048576,
             os.path.getsize(dst)*8*48000/1024/n/1000))
