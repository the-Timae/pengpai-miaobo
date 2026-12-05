"""setout.py —— 按名字子串把系统默认播放设备切过去（给 Java 界面调用）

  python setout.py "USB Audio"      # 切到回环用的假声卡
  python setout.py --list           # 列出所有渲染端点
  python setout.py --current        # 当前默认输出
"""
import sys
import time
import policycfg

PY_OK = True


def names():
    out = []
    try:
        import soundcard as sc
        for m in sc.all_speakers():
            out.append(str(m.name))
    except Exception:
        pass
    return out


def cur_default():
    try:
        import soundcard as sc
        return str(sc.default_speaker().name)
    except Exception:
        return '(未知)'


def switch(sub):
    # render_ids() 顺序和 sc.all_speakers() 顺序一致，靠子串匹配名字
    spk = names()
    ids = policycfg.render_ids()
    if len(spk) != len(ids):
        # 数量对不上时退回逐个试探：切完看默认输出有没有变
        for i, did in enumerate(ids):
            before = cur_default()
            policycfg.set_default(did)
            time.sleep(0.12)
            now = cur_default()
            if now != before and sub.lower() in now.lower():
                return True, now
        return False, cur_default()
    for nm, did in zip(spk, ids):
        if sub.lower() in nm.lower():
            policycfg.set_default(did)
            time.sleep(0.2)
            return True, cur_default()
    return False, cur_default()


if __name__ == '__main__':
    if len(sys.argv) < 2 or sys.argv[1] == '--list':
        for n in names():
            print(n)
        sys.exit(0)
    if sys.argv[1] == '--current':
        print(cur_default())
        sys.exit(0)
    ok, now = switch(sys.argv[1])
    print(('OK ' if ok else 'FAIL ') + now)
