import socket, sys, os, time, json, hashlib, hmac, re, threading, struct
from Crypto.Cipher import AES

# Windows 默认定时器粒度 15.6ms，会让发送节奏出现 20~40ms 的迟到尖峰；拉到 1ms
try:
    import ctypes
    ctypes.windll.winmm.timeBeginPeriod(1)
except Exception:
    pass

TARGET = sys.argv[1] if len(sys.argv) > 1 else '192.168.1.10'
MYIP = sys.argv[2] if len(sys.argv) > 2 else '192.168.1.2'
RTPFILE = sys.argv[3] if len(sys.argv) > 3 else 'rtp_replay.bin'
PLAYSEC = float(sys.argv[4]) if len(sys.argv) > 4 else 12.0
STARTEP = float(sys.argv[5]) if len(sys.argv) > 5 else 0.0   # 绝对起播时刻(epoch秒), 用于多台对齐

def mk(cmd, flag, seq, payload):
    return (b'\x24' + cmd.to_bytes(2, 'big') + bytes([flag]) +
            seq.to_bytes(4, 'little') + bytes([len(payload)]) + payload)

def shift(s):
    return ''.join(chr(ord(c) + 0x31) if '0' <= c <= '9' else c for c in s)

def crc32_mpeg2(data):
    crc = 0xFFFFFFFF
    for b in data:
        crc ^= (b << 24) & 0xFFFFFFFF
        for _ in range(8):
            crc = ((crc << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if crc & 0x80000000 else (crc << 1) & 0xFFFFFFFF
    return crc

def bswap32(v):
    return int.from_bytes(v.to_bytes(4, 'big'), 'little')

class Chan:
    def __init__(self, key):
        self.k16 = key[:16].encode()
        self.prev = None
        self.rprev = None
        self.seq = 0
    def encrypt(self, cmd, sub, plain, flag=0, seq=None):
        if seq is None:
            self.seq += 1
            seq = self.seq
        else:
            self.seq = seq
        plain = plain + b'\x00' * ((-len(plain)) % 16)
        iv = self.prev[-16:] if self.prev else self.k16
        ct = AES.new(self.k16, AES.MODE_CBC, iv).encrypt(plain)
        self.prev = ct
        integ = bswap32(crc32_mpeg2(ct)).to_bytes(4, 'big')
        return mk(cmd, flag, seq, b'\x00\x07\x01' + sub.to_bytes(2, 'big') + integ + ct)

# ============ 1. 8899 认证 ============
print('== 连接 %s:8899 ==' % TARGET)
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.settimeout(8)
s.connect((TARGET, 8899))
myport = s.getsockname()[1]
key = hashlib.md5(shift(TARGET + '8899' + MYIP + str(myport)).encode()).hexdigest()
ch = Chan(key)
print('   authKey=%s' % key)

s.settimeout(0.7)
try: s.recv(4096)
except socket.timeout: pass

s.sendall(mk(0x0036, 0, 0, b'2.1.4052010\x00'))
offer = json.dumps({"authKeyTypes": 1, "authAlgorithmTypes": 7, "integrityTypes": 1,
                    "aesKeyTypes": 3, "aesIvTypes": 3}, separators=(',', ':')).encode()
s.sendall(mk(0x1400, 0, 1, b'\x03cmd\x1e' + len(offer).to_bytes(4, 'big') + offer))

my_authmsg = hashlib.md5(str(int(time.time() * 1e6)).encode()).hexdigest()
js = ('{\n\t"authMsg": "%s" \n} \n' % my_authmsg).encode()
s.sendall(ch.encrypt(0x1402, 0xE002, b'\x03cmd\x1e' + len(js).to_bytes(4, 'big') + js, seq=2))

auth_ok = False
t0 = time.time()
while time.time() - t0 < 4.0 and not auth_ok:
    try:
        d = s.recv(8192)
    except socket.timeout:
        continue
    if not d:
        print('  [认证阶段被关闭]'); sys.exit(1)
    i = 0
    while i + 9 <= len(d) and d[i] == 0x24:
        ln = d[i+8]
        if i + 9 + ln > len(d): break
        cmd = int.from_bytes(d[i+1:i+3], 'big'); seq = int.from_bytes(d[i+4:i+8], 'little')
        pl = d[i+9:i+9+ln]; i += 9 + ln
        if pl[:3] == b'\x00\x07\x01' and len(pl[9:]) % 16 == 0 and len(pl[9:]) >= 16:
            pt = AES.new(ch.k16, AES.MODE_CBC, ch.rprev[-16:] if ch.rprev else ch.k16).decrypt(pl[9:])
            ch.rprev = pl[9:]
            m = pt.decode('utf-8', 'replace')
            mm = re.search(r'"authMsg"\s*:\s*"([0-9a-fA-F]{32})"', m)
            if mm:
                ack = hmac.new(key.encode(), mm.group(1).encode(), hashlib.sha256).hexdigest()
                js2 = ('{\n\t"authMsgAck": "%s",\n\t"result": "0" \n} \n' % ack).encode()
                s.sendall(ch.encrypt(0x1403, 0xE00F, b'\x03ack\x1e' + len(js2).to_bytes(4, 'big') + js2, seq=0))
                print('   >> 挑战已应答 ack=%s' % ack[:16])
            elif '"result"' in m:
                print('   >> 音箱确认 result=%s' % m.replace('\n', ' ')[:120])
                auth_ok = True
print('认证完成:', auth_ok)
if not auth_ok:
    sys.exit(1)

# ============ 2. 监听端口 ============
ls = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
ls.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
ls.bind(('0.0.0.0', 0))
ls.listen(4)
wfd_port = ls.getsockname()[1]
print('== 本地 RTSP 监听端口 %d ==' % wfd_port)

# 计时服务器（UDP，仅占位）
udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
udp.bind(('0.0.0.0', 0))
timer_port = udp.getsockname()[1]

# ============ 3. 发送 Open 帧 ============
src = json.dumps({"ref_channel": "controlcenter", "ref_function": "stereo",
                  "ref_content": "music_wangyiyun"}, separators=(',', ':')).encode()
s.sendall(ch.encrypt(0x0040, 0xE009, src))
url = ('wfd://%s:%d?mirrorMode=1' % (MYIP, wfd_port)).encode()
s.sendall(ch.encrypt(0x0000, 0xE00A, url))
print('== 已发 Open: %s ==' % url.decode())

# 心跳线程
stop = {'v': False}
sendlock = threading.Lock()

VOL = int(sys.argv[6]) if len(sys.argv) > 6 else None
OFF = int(sys.argv[7]) if len(sys.argv) > 7 else 0   # 起始帧偏移(帧数, 每帧21.33ms)，用于给不同设备推不同内容
POSW = [0.0]
_LASTREP = [0.0]   # 上次打印设备回报的时刻（限流）
TRIM = float(sys.argv[8]) if len(sys.argv) > 8 else 0.0   # 起播延迟(秒)，用于逐台对齐（晚出声的台少给这么多秒）
if OFF:
    print('== 起始帧偏移 OFF=%d (约 %.2fs) ==' % (OFF, OFF * 0.0213333))
META_TMPL = ('{"mArtist":"The Weeknd\\/Labrinth","mAlbum":"Beauty Behind The Madness",'
             '"mTitle":"Losers","mDuration":281146,"id":"","mCoverUrl":"","status":2,'
             '"volume":%d,"mExtension":3,"mArt":"","mSourceName":"PC-Cast","mDeviceState":2}')

def heartbeat():
    while not stop['v']:
        time.sleep(4)
        try:
            with sendlock:
                s.sendall(ch.encrypt(0x001A, 0xE010, b'\x00' * 16))
        except Exception:
            return

VOLF = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'live_vol.txt')

def meta_loop():
    if VOL is None:
        return
    # 真正的音量指令: cmd=0x000c sub=0xe00c, 明文 = uint32BE(volume) + 12字节0 (抓包实证)
    # 音量值每 0.4s 从 live_vol.txt 读一次, 变了就立刻下发, 没变也每 2s 补一发
    last = None
    t_last = 0.0
    while not stop['v']:
        v = VOL
        try:
            v = int(open(VOLF, encoding='utf-8').read().strip())
        except Exception:
            v = VOL
        now = time.time()
        if v != last:
            # 只在“值变了”时下发一次；不再每 2s 重复发——重复发会和引擎的 8899 通道
            # 抢同一台设备的音量，两边值不一致时就会出现“一边大一边小”
            try:
                with sendlock:
                    s.sendall(ch.encrypt(0x000C, 0xE00C, struct.pack('>I', v) + b'\x00' * 12))
                print('== 音量下发 %d ==' % v)
                last = v
                t_last = now
            except Exception as e:
                # 设备会在某些时机主动断这条控制连接（WinError 10053），断了就别再重试，
                # 音量交给引擎的 8899 通道继续维护
                print('== 音量通道已关闭（%s），改由引擎维护 ==' % e)
                return
            # 顺手听一下设备回执，确认真实音量有没有变化
            try:
                import socket as _sk
                s.settimeout(0.25)
                t_ack = time.time() + 0.5
                while time.time() < t_ack:
                    try:
                        d = s.recv(8192)
                    except _sk.timeout:
                        break
                    if not d:
                        break
                    i = 0
                    while i + 9 <= len(d) and d[i] == 0x24:
                        ln = d[i + 8]
                        if i + 9 + ln > len(d):
                            break
                        cmd = int.from_bytes(d[i + 1:i + 3], 'big')
                        pl = d[i + 9:i + 9 + ln]
                        i += 9 + ln
                        if pl[:3] == b'\x00\x07\x01' and len(pl[9:]) >= 16 and len(pl[9:]) % 16 == 0:
                            pt = ch.decrypt(pl[9:])
                            if pt and cmd == 0x0022:
                                txt = pt.decode('utf-8', 'replace')
                                mm = re.search(r'"volume"\s*:\s*(\d+)', txt)
                                if mm:
                                    print('== 设备回读音量 %s ==' % mm.group(1))
            except Exception:
                pass
            finally:
                try:
                    s.settimeout(0.7)
                except Exception:
                    pass
        time.sleep(0.4)

threading.Thread(target=heartbeat, daemon=True).start()
threading.Thread(target=meta_loop, daemon=True).start()
if VOL is not None:
    print('== 音量下发已启用: volume=%d ==' % VOL)

# ============ 4. RTSP ============
ctrl, peer = None, None
for _at in range(1, 4):
    ls.settimeout(5)
    try:
        ctrl, peer = ls.accept()
        break
    except socket.timeout:
        if _at < 3:
            print('   第 %d 次 Open 未回连，2s 后重发（设备可能还挂着旧会话）' % _at, flush=True)
            time.sleep(2)
            try:
                s.sendall(ch.encrypt(0x0040, 0xE009, src))
                s.sendall(ch.encrypt(0x0000, 0xE00A, url))
            except Exception as _ex:
                print('!! 重发 Open 失败: %s' % _ex, flush=True)
                break
if ctrl is None:
    print('!! 音箱没有回连（已重发 3 次）：设备侧还占着旧投屏会话，需要给这台断电重启')
    sys.exit(1)
print('== 控制连接来自 %s:%d ==' % peer)
ctrl.settimeout(6)

buf = {'d': b''}
def read_msg(timeout=3.0):
    ctrl.settimeout(timeout)
    while True:
        if b'\r\n\r\n' in buf['d']:
            head, rest = buf['d'].split(b'\r\n\r\n', 1)
            cl = 0
            for line in head.split(b'\r\n'):
                if line.lower().startswith(b'content-length:'):
                    cl = int(line.split(b':')[1].strip())
            if len(rest) >= cl:
                body = rest[:cl]
                buf['d'] = rest[cl:]
                lines = head.decode('utf-8', 'replace').split('\r\n')
                return lines[0], lines[1:], body
        try:
            d = ctrl.recv(8192)
        except socket.timeout:
            return None, None, None
        if not d:
            return None, None, None
        buf['d'] += d

def send_req(method, url, cseq, extra=None, body=b''):
    hdrs = ['%s %s RTSP/1.0' % (method, url),
            'Date: ' + time.strftime('%a, %d %b %Y %H:%M:%S +0000', time.gmtime()),
            'Server: ', 'CSeq: %d' % cseq]
    if body:
        hdrs += ['Content-Type: text/parameters', 'Content-Length: %d' % len(body)]
    if extra:
        hdrs += extra
    ctrl.sendall(('\r\n'.join(hdrs) + '\r\n\r\n').encode() + body)

def send_resp(cseq, extra=None, body=b''):
    hdrs = ['RTSP/1.0 200 OK',
            'Date: ' + time.strftime('%a, %d %b %Y %H:%M:%S +0000', time.gmtime()),
            'Server: ', 'CSeq: %d' % cseq]
    if extra:
        hdrs += extra
    if body:
        hdrs += ['Content-Type: text/parameters', 'Content-Length: %d' % len(body)]
    ctrl.sendall(('\r\n'.join(hdrs) + '\r\n\r\n').encode() + body)

IMAGE_PORT = {'v': None}
SESSION = '719885386'

def pump(until, timeout=4.0, tag=''):
    """读消息并处理；until(kind, line, cseq, extra, body) 返回 True 时结束"""
    end = time.time() + timeout
    while time.time() < end:
        line, hdrs, body = read_msg(min(1.5, max(0.2, end - time.time())))
        if line is None:
            continue
        kv = {}
        for h in hdrs:
            if ':' in h:
                k, v = h.split(':', 1)
                kv[k.strip().lower()] = v.strip()
        cseq = int(kv.get('cseq', '0').split()[0]) if kv.get('cseq') else 0
        is_resp = line.startswith('RTSP/')
        print('   %s %-16s cseq=%s %s' % ('<res' if is_resp else '<REQ', line[:40], cseq, tag))
        if not is_resp:
            m = line.split(' ')[0]
            if m == 'OPTIONS':
                send_resp(cseq, ['Public: org.wfa.wfd1.0, SETUP, TEARDOWN, PLAY, PAUSE, GET_PARAMETER, SET_PARAMETER'])
            elif m == 'SETUP':
                mp = kv.get('multiport', '')
                mm = re.search(r'image_port=(\d+)', mp)
                if mm:
                    IMAGE_PORT['v'] = int(mm.group(1))
                    print('   ** image_port = %d' % IMAGE_PORT['v'])
                send_resp(cseq, ['Session: %s;timeout=20' % SESSION,
                                 'Transport: RTP/AVP/TCP;interleaved=0-1;'])
            elif m == 'PLAY':
                send_resp(cseq, ['Session: %s;timeout=20' % SESSION, 'Range: npt=now-'])
            elif m in ('GET_PARAMETER', 'SET_PARAMETER', 'VIDEO_LATENCY', 'TIME_OFFSET'):
                send_resp(cseq)
            if until('req', m, cseq, kv, body):
                return True
        else:
            if until('res', line, cseq, kv, body):
                return True
    return False

udp_ip_u32 = int.from_bytes(socket.inet_aton(MYIP), 'big')
send_req('OPTIONS', '*', 1, extra=['Require: org.wfa.wfd1.0',
                                   'wfd_timer_server_port:%d:%d' % (udp_ip_u32, timer_port),
                                   'lib_version: miplaycast_os3_release1.5 3.1.25072920'])
pump(lambda k, m, c, kv, b: k == 'res' and c == 1, tag='OPTIONS')
pump(lambda k, m, c, kv, b: k == 'req' and m == 'OPTIONS', tag='等待对端OPTIONS')

params = ('wfd_content_SP_protection\r\nwfd_video_formats\r\nwfd_video_enctype\r\nwfd_video_gamuttype\r\n'
          'wfd_video_bitrate\r\nwfd_dynamic_video_enable\r\nwfd_current_video_info\r\nwfd_audio_codecs_v2\r\n'
          'wfd_client_rtp_ports\r\nwfd_tcp_enable\r\nwfd_tcp_multi_session_enable\r\nwfd_support_secure_win\r\n'
          'wfd_mirror_control_enable\r\nwfd_standby_resume_capability\r\nwfd_image_enable_v2\r\n').encode()
send_req('GET_PARAMETER', 'rtsp://localhost/wfd1.0', 2, body=params)
pump(lambda k, m, c, kv, b: k == 'res' and c == 2, tag='GET_PARAMETER')

ACH = int(os.environ.get('ACH', '1') or 1)
sp = ('wfd_type_encryp: 0 1 1 0 0\r\nwfd_audio_codecs_v2: 1 %d\r\n'
      'wfd_client_rtp_ports: RTP/AVP/TCP;interleaved mode=play\r\n'
      'wfd_presentation_URL: rtsp://%s/wfd1.0/streamid=0 none\r\n' % (ACH, MYIP)).encode()
print('== 声道协商 %dch ==' % ACH, flush=True)
send_req('SET_PARAMETER', 'rtsp://localhost/wfd1.0', 3, body=sp)
pump(lambda k, m, c, kv, b: k == 'res' and c == 3, tag='SET_PARAMETER(caps)')

send_req('SET_PARAMETER', 'rtsp://localhost/wfd1.0', 4, body=b'wfd_trigger_method: SETUP\r\n')
pump(lambda k, m, c, kv, b: k == 'res' and c == 4, tag='trigger SETUP')
pump(lambda k, m, c, kv, b: k == 'req' and m == 'SETUP', tag='等待SETUP')
pump(lambda k, m, c, kv, b: k == 'req' and m == 'PLAY', tag='等待PLAY')

send_req('TIME_OFFSET', 'rtsp://localhost/wfd1.0', 5,
         extra=['TimeOffset:0', 'Content-Length: 0'])
pump(lambda k, m, c, kv, b: k == 'res' and c == 5, tag='TIME_OFFSET', timeout=3)

print('== RTSP 协商完成, image_port=%s ==' % IMAGE_PORT['v'])

def vtst():
    """探测：投放中到底哪条通道能改真实音量"""
    time.sleep(3.0)
    n = [900]
    def req(method, tag, body=b'', extra=None):
        n[0] += 1
        try:
            send_req(method, 'rtsp://localhost/wfd1.0', n[0], extra=extra, body=body)
            print('  [V] 发出 %s (CSeq %d)' % (tag, n[0]), flush=True)
        except Exception as e:
            print('  [V] %s 发送失败: %s' % (tag, e), flush=True)
        time.sleep(2.0)
    req('GET_PARAMETER', 'GET volume?', b'volume\r\nwfd_volume\r\n')
    req('SET_PARAMETER', 'SET volume:55', b'volume: 55\r\n')
    req('SET_PARAMETER', 'SET wfd_volume:55', b'wfd_volume: 55\r\n')
    try:
        ctrl.sendall(ch.encrypt(0x000C, 0xE00C, struct.pack('>I', 55) + b'\x00' * 12))
        print('  [V] 二进制 0x000C 音量帧已打给 ctrl', flush=True)
    except Exception as e:
        print('  [V] 二进制帧失败: %s' % e, flush=True)
    time.sleep(2.0)

if os.environ.get('VTST'):
    threading.Thread(target=vtst, daemon=True).start()


def mtst():
    """元数据探测：投屏会话里能不能把"正在播放"的信息推给设备。
    只对 METADATA_IP 指定的那台发（默认关闭），四种写法各试一次，看设备回什么码。"""
    only = os.environ.get('METADATA_IP', '')
    if only and TARGET != only:
        return
    time.sleep(4.0)
    n = [920]
    def req(method, tag, body=b'', extra=None):
        n[0] += 1
        head = list(extra or [])
        try:
            send_req(method, 'rtsp://localhost/wfd1.0', n[0], extra=head, body=body)
            print('  [M] 发出 %s (CSeq %d) %r' % (tag, n[0], body[:80]), flush=True)
        except Exception as e:
            print('  [M] %s 发送失败: %s' % (tag, e), flush=True)
        time.sleep(2.5)
    # 1) 标准 text/parameters
    req('SET_PARAMETER', 'title/artist/album',
        b'title: TestTitle\r\nartist: TestArtist\r\nalbum: TestAlbum\r\n',
        ['Content-Type: text/parameters'])
    # 2) JSON 体
    req('SET_PARAMETER', 'json mediainfo',
        b'{"title":"TestTitle","artist":"TestArtist","album":"TestAlbum","duration":215000}',
        ['Content-Type: application/json'])
    # 3) 小爱风格键值
    req('SET_PARAMETER', 'miplay metadata kv',
        b'miplay_mediainfo: {"title":"TestTitle","artist":"TestArtist"}\r\n')
    # 4) 反向问设备支持什么
    req('GET_PARAMETER', 'GET metadata?',
        b'metadata\r\nmiplay_mediainfo\r\nmute\r\n')


if os.environ.get('MTST'):
    threading.Thread(target=mtst, daemon=True).start()

IDX = int(sys.argv[9]) if len(sys.argv) > 9 else -1
if IDX >= 0:
    try:
        open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ready_%d.flag' % IDX),
             'w').write('%.3f' % time.time())
    except Exception:
        pass

# ============ 5. 建立媒体连接 ============
media = {'s': None}
deadline = time.time() + 6
while time.time() < deadline and media['s'] is None:
    try:
        ls.settimeout(1.0)
        c2, p2 = ls.accept()
    except socket.timeout:
        continue
    print('   新回连 %s:%d' % p2)
    if IMAGE_PORT['v'] and p2[1] == IMAGE_PORT['v']:
        media['s'] = c2
        try:
            c2.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            c2.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 19)   # 512KB 发送缓冲，吸收系统抖动
        except Exception:
            pass
        print('   ** 该连接即媒体口（TCP_NODELAY + 512KB 发送缓冲）')
    else:
        c2.settimeout(1.0)
if media['s'] is None:
    print('!! 没拿到媒体连接（可能有连接被复用）')
    sys.exit(1)

# ============ 6. 推 RTP ============
LIVE = (RTPFILE == 'live')
if LIVE:
    import collections
    dq = collections.deque()

    def _rd():
        b = sys.stdin.buffer
        while True:
            h = b.read(4)
            if not h:
                break
            ln = int.from_bytes(h, 'big')
            body = b.read(ln) if ln else b''
            if ln and not body:
                break
            if not ln:
                continue
            if len(dq) > 400:
                continue
            dq.append((time.time(), body))
    threading.Thread(target=_rd, daemon=True).start()
    frames = None
    PLAYSEC = 1e9
    print('== LIVE 模式, 等喂帧 ==')
else:
    data = open(RTPFILE, 'rb').read()
    frames = []
    i = 0
    while i + 4 <= len(data):
        if data[i] != 0x24:
            i += 1
            continue
        ln = int.from_bytes(data[i+2:i+4], 'big')
        end = i + 4 + ln
        if end > len(data): break
        frames.append(data[i:end])
        i = end
    print('== 待推 RTP 帧 %d ==' % len(frames))

# 后台继续应答控制请求
def ctrl_loop():
    while True:
        try:
            line, hdrs, body = read_msg(1.0)
        except Exception:
            return
        if line is None:
            continue
        kv = {}
        for h in hdrs:
            if ':' in h:
                k, v = h.split(':', 1)
                kv[k.strip().lower()] = v.strip()
        cseq = int(kv.get('cseq', '0').split()[0]) if kv.get('cseq') else 0
        if line.startswith('RTSP/') and cseq >= 900:
            print('  [V] 设备应答 %s CSeq=%d body=%r' % (line.strip(), cseq, body[:300]), flush=True)
            continue
        if not line.startswith('RTSP/'):
            if line.split(' ')[0] == 'VIDEO_LATENCY':
                # 设备每秒回好几次，全打出来长会话能把日志写成几百 MB；30s 一条足够看状态
                if time.time() - _LASTREP[0] > 30.0:
                    _LASTREP[0] = time.time()
                    print('   [音箱回报] rtpPacketNum=%s bitrate=%s latency=%s' % (
                        kv.get('rtppacketnum', '?'), kv.get('bitrate', '?'), kv.get('latency', '?')))
                # 把每台自己上报的缓冲延迟写成遥测文件，引擎靠它算四台的真实错位
                try:
                    _lm = int(float(kv.get('latency', '-1')))
                except Exception:
                    _lm = -1
                if IDX >= 0 and _lm >= 0:
                    try:
                        open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                          'lat_%d.txt' % IDX), 'w').write('%d %.3f' % (_lm, time.time()))
                    except Exception:
                        pass
                try:
                    pn = int(kv.get('rtppacketnum', '-1'))
                except Exception:
                    pn = -1
                # 播放位置遥测：包号就是这台"播到第几帧"的真值，比它自报 latency 可靠得多
                if IDX >= 0 and pn >= 0 and time.time() - POSW[0] > 0.5:
                    POSW[0] = time.time()
                    try:
                        open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                          'pos_%d.txt' % IDX), 'w').write('%d %.3f' % (pn, time.time()))
                    except Exception:
                        pass
                if pn >= 0:
                    if pn != LASTPK[0]:
                        LASTPK[0] = pn
                        LASTPK[1] = time.time()
                    elif time.time() - LASTPK[1] > 3.5 and n > 200:
                        # 包号连续 3.5 秒不动：设备在重缓冲/卡住，主动自愈，别让它默默错位
                        print('  [告警] 设备上报包号停在 %d 已 %.1fs，判定卡缓冲' % (pn, time.time() - LASTPK[1]), flush=True)
                        if IDX >= 0:
                            try:
                                open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stall_%d.flag' % IDX), 'w').write('%.3f' % time.time())
                            except Exception:
                                pass
                        LASTPK[1] = time.time()
            send_resp(cseq)
LASTPK = [0, time.time()]     # 设备回报的 RTP 包号 / 最后变化时间
threading.Thread(target=ctrl_loop, daemon=True).start()

t0 = time.time()
n = 0
FRAME_DT = 0.0213333          # 1024 样本 @48k（AAC 一帧就是 1024，不能再小）
PREROLL = int(os.environ.get('PREROLL', '1'))   # 预灌帧：1 帧=21.3ms，实测 15s 播放仍 0 欠帧，已是最低可用值
LEADF = int(os.environ.get('LEADF', '0'))   # 额外提前 LEADF 帧发送，用缓冲吸收卡顿
SEQ0 = 0
TS0 = 0x1000
try:
    import ctypes
    ctypes.windll.winmm.timeBeginPeriod(1)   # 把系统定时器精度提到 1ms
except Exception:
    pass

def patch(fr, i):
    """改写 RTP 头：seq 连续、ts 每帧 +1920，便于多台严格对齐"""
    rtp = fr[4:]
    return fr[:4] + rtp[:2] + struct.pack('>H', (SEQ0 + i) & 0xFFFF) + \
           struct.pack('>I', (TS0 + i * 1920) & 0xFFFFFFFF) + \
           b'\xDE\xAD\xBE\xEF' + rtp[12:]

EPF = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ep.txt')
STOPF = os.environ.get('STOPFLAG')
HB = os.environ.get('HBFILE')          # 引擎心跳文件：引擎没了就自己退出，避免变成僵尸占着音箱


def _hb_watch():
    while True:
        try:
            if not HB:
                return
            if not os.path.exists(HB):
                print('!! 引擎心跳消失，pc_cast 自行退出', flush=True)
                os._exit(0)
            if time.time() - os.stat(HB).st_mtime > 6.0:
                print('!! 引擎心跳超时 %.1fs，pc_cast 自行退出' % (time.time() - os.stat(HB).st_mtime), flush=True)
                os._exit(0)
        except Exception:
            pass
        time.sleep(0.5)


if HB:
    threading.Thread(target=_hb_watch, daemon=True).start()
SKIP0 = 0
if STARTEP < 0:
    print('== 已就绪，等统一时刻信号 ==')
    t_w = time.time()
    while time.time() - t_w < 20.0:
        try:
            v = float(open(EPF, encoding='utf-8-sig').read().strip())
            if os.environ.get('DBGEP'):
                print('   [ep] v=%.3f now=%.3f' % (v, time.time()), flush=True)
            if v > time.time():
                STARTEP = v
                break
            if v > time.time() - 3.0:
                # 已经过了统一时刻：不要靠“丢几帧”去凑，那是几十毫秒的残差，
                # 四台之间就变成梳状滤波（听感上像回声）。直接退出，让引擎四台一起重来。
                print('   [ep] 统一时刻已过 %.0fms，退出等四台重对齐' % ((time.time() - v) * 1000), flush=True)
                try:
                    open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                      'stall_%d.flag' % (IDX if IDX >= 0 else 0)), 'w').write('late')
                except Exception:
                    pass
                os._exit(0)
        except Exception as e:
            if os.environ.get('DBGEP'):
                print('   [ep] 读取失败 %r' % e, flush=True)
        time.sleep(0.05)
    if not STARTEP:
        print('!! 没等到统一时刻，退回本地起播')
        STARTEP = time.time() + 0.3
if STARTEP:
    wait = STARTEP - time.time()
    print('== 等待对齐起播, 还有 %.2fs (trim %.3fs) ==' % (wait, TRIM))
    if wait > 0:
        time.sleep(wait)
if TRIM > 0:
    time.sleep(TRIM)
start = time.perf_counter()

# 发送进程也提优先级，并把当前线程设为最高级——发包节拍是硬实时的，不能被系统抢走
try:
    import ctypes
    _k = ctypes.windll.kernel32
    _k.SetPriorityClass(_k.GetCurrentProcess(), 0x00008000)     # ABOVE_NORMAL_PRIORITY_CLASS
    _k.SetThreadPriority(_k.GetCurrentThread(), 2)              # THREAD_PRIORITY_HIGHEST
except Exception:
    pass

# ============ RTCP A/V 同步锚点 ============
# 之前只发 RTP，从不发 RTCP Sender Report。设备拿不到"RTP时间戳 ↔ 墙上时间"的映射，
# 只能自己按到达时间自由跑缓冲 → 每台缓冲深度随机（0~180ms），四台必然错位。
# 补上 SR(200)+SDES(202)：四台都按同一个绝对时刻表回放，缓冲深的会自动跳过积压。
RTCP_ON = os.environ.get('RTCP', '1') != '0'
RTCP_LOOK = float(os.environ.get('RTCP_LOOK', '0.045'))   # 起播余量默认值（引擎会用 look.txt 动态覆盖）
LOOKF = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'look.txt')


def _look():
    """引擎会按卡顿情况动态写 look.txt（毫秒）：稳就压低，抖就抬高点换稳定"""
    try:
        v = float(open(LOOKF, encoding='utf-8-sig').read().strip())
        if 10 <= v <= 200:
            return v / 1000.0
    except Exception:
        pass
    return RTCP_LOOK
SSRC = 0xDEADBEEF
WALL0 = time.time()
NTP_EPOCH = 2208988800
_pk = [0, 0]


def _rtcp(i):
    ts = (TS0 + i * 1920) & 0xFFFFFFFF
    t = WALL0 + (i - LEADF) * FRAME_DT + _look()
    sec = int(t) + NTP_EPOCH
    frac = int((t - int(t)) * 4294967296.0) & 0xFFFFFFFF
    sr = struct.pack('>BBHI', 0x80, 200, 6, SSRC) + \
        struct.pack('>IIII', sec, frac, ts, _pk[0]) + struct.pack('>I', _pk[1])
    cn = b'miplay-pc'
    item = bytes([1, len(cn)]) + cn + b'\x00'
    item += b'\x00' * ((4 - len(item) % 4) % 4)
    body = struct.pack('>I', SSRC) + item
    sdes = struct.pack('>BBH', 0x81, 202, len(body) // 4 - 1) + body
    out = b''
    for p in (sr, sdes):
        out += b'$' + bytes([1]) + struct.pack('>H', len(p)) + p
    return out


def send_rtcp(i):
    if not RTCP_ON:
        return
    try:
        media['s'].sendall(_rtcp(i))
    except Exception as ex:
        print('  [rtcp] 发送失败 %r' % ex, flush=True)


# 预灌
if LIVE and SKIP0:
    for _ in range(SKIP0):
        t_w = time.perf_counter()
        while not dq and time.perf_counter() - t_w < 30.0:
            time.sleep(0.003)
        if not dq:
            break
        dq.popleft()
    print('   [ep] 已丢弃开头 %d 帧以对齐时间轴' % SKIP0, flush=True)
for k in range(PREROLL):
    if LIVE:
        t_w = time.perf_counter()
        while not dq and time.perf_counter() - t_w < 120.0:
            time.sleep(0.003)
        if not dq:
            print('!! 预灌时无数据'); sys.exit(1)
        fr0 = dq.popleft()[1]
    else:
        fr0 = frames[(k + OFF) % len(frames)]
    try:
        media['s'].sendall(patch(fr0, k))
    except Exception as ex:
        print('!! 预灌失败', ex); sys.exit(1)
n += PREROLL
_pk[0], _pk[1] = n, n * 430
send_rtcp(PREROLL)      # 先把时钟锚点发出去，再送第一帧

idx = 0
underrun = 0
skip_n = 0
stall_last = [0.0]
late_max = 0.0
late_n = 0
gap_log = []
last_w = time.perf_counter()
FLUSHF = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'flush.seq')
try:
    flush_mt = os.stat(FLUSHF).st_mtime
except Exception:
    flush_mt = 0.0
while time.perf_counter() - start < PLAYSEC:
    if idx % 16 == 0:
        # 恢复播放时四台一起丢掉待机期残留帧，保证偏移一致（对齐不会跑掉）
        try:
            mt = os.stat(FLUSHF).st_mtime
            if mt != flush_mt:
                flush_mt = mt
                k_d = len(dq)
                dq.clear()
                if k_d:
                    print('  [恢复] 丢弃残留 %d 帧，四台同拍接回' % k_d, flush=True)
        except Exception:
            pass
    if STOPF and os.path.exists(STOPF):
        print('== 收到优雅停止：发 TEARDOWN 释放会话 ==', flush=True)
        print('== [统计] 已发 %d 帧, 欠帧 %d, 最大迟到 %.1fms, 超15ms %d 次 ==' % (
            n, underrun, late_max * 1000, late_n), flush=True)
        try:
            n900 = 910
            send_req('TEARDOWN', 'rtsp://localhost/wfd1.0', n900)
        except Exception:
            pass
        time.sleep(0.15)
        stop['v'] = True
        try:
            ctrl.close()
        except Exception:
            pass
        try:
            s.close()
        except Exception:
            pass
        os._exit(0)
    due = start + (idx + PREROLL - LEADF) * FRAME_DT
    while True:
        left = due - time.perf_counter()
        if left <= 0:
            break
        if left > 0.002:
            time.sleep(left - 0.0015)
    now = time.perf_counter()
    late = now - due
    if late > 0.25 and IDX >= 0 and time.perf_counter() - start > 3.0 and time.time() - stall_last[0] > 5.0:
        stall_last[0] = time.time()
        print('  [告警] 调度落后 %.0fms，已不可能对齐，主动重来' % (late * 1000), flush=True)
        try:
            open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stall_%d.flag' % IDX), 'w').write('%.3f' % time.time())
        except Exception:
            pass
    if late > 0.015:
        late_n += 1
        gap_log.append(round(late * 1000, 1))
        if late > late_max:
            late_max = late
    gi = PREROLL + idx
    if LIVE:
        wait_t0 = time.perf_counter()
        while not dq:
            time.sleep(0.003)
            if time.perf_counter() - wait_t0 > 0.8:
                break
        if not dq:
            underrun += 1
            idx += 1
            continue
        ts_arr, fr = dq.popleft()
    else:
        fr = frames[(gi + OFF) % len(frames)]
    try:
        t_s = time.perf_counter()
        media['s'].sendall(patch(fr, gi))
        d_s = time.perf_counter() - t_s
        if d_s > 0.5 and IDX >= 0 and time.time() - stall_last[0] > 5.0:
            stall_last[0] = time.time()
            print('  [告警] 单帧发送阻塞 %.0fms，这台可能被设备重缓冲了' % (d_s * 1000), flush=True)
            try:
                open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stall_%d.flag' % IDX), 'w').write('%.3f' % time.time())
            except Exception:
                pass
    except Exception as ex:
        print('!! 发送失败', ex)
        stop['v'] = True
        break
    n += 1
    _pk[0], _pk[1] = n, n * 430
    if RTCP_ON and n % 470 == 0:     # 每 ~10s 才刷新锚点：刷新太勤会让设备反复判迟、跳包重缓冲
        send_rtcp(gi + 1)
    idx += 1
    if n % 2000 == 0:
        print('.. 已发 %d 帧, 队列 %d' % (n, len(dq) if LIVE else 0))
print('== 已推送 %d 帧, 用时 %.2fs ==' % (n, time.perf_counter() - start))
print('== 欠帧 %d 次 ==' % underrun)
print('== 追赶丢帧合计 %d 帧（约 %.2fs）==' % (skip_n, skip_n * 0.0213))
print('== 调度: 最大迟到 %.1fms, 超过15ms 共 %d 次 %s ==' % (
    late_max * 1000, late_n, ('(前 10: ' + ','.join('%.0f' % g for g in gap_log[:10]) + ')') if gap_log else ''))
stop['v'] = True
time.sleep(0.5)
try:
    ctrl.sendall(b'\r\n')
except Exception:
    pass
