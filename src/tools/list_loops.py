"""列出当前系统里可用的回环设备，供界面校准旧配置。
第一行 DEFAULT:<默认回环名>，后面每行 NAME<TAB>ID。
只保留当前真实存在的端点，避免已卸载的虚拟声卡残留在下拉列表里。
"""
import json
import soundcard as sc

entries = [{'name': str(m), 'id': str(getattr(m, 'id', ''))}
           for m in sc.all_microphones(include_loopback=True) if str(m).startswith('<Loopback')]
all_entries = entries
names = [e['name'] for e in entries]
default = None
try:
    spk = sc.default_speaker()
    key = str(getattr(spk, 'name', spk)).lower()
    for n in names:
        if key in n.lower():
            default = n
            break
    if default is None:
        for n in names:
            low = n.lower()
            if 'voicemeeter' not in low and 'cable' not in low:
                default = n
                break
except Exception:
    pass
if default is None and names:
    default = names[0]
print('DEFAULT:' + (default or ''))
for e in all_entries:
    print(e['name'] + '\t' + e['id'])
try:
    with open('loops.json', 'w', encoding='utf-8') as f:
        json.dump({'default': default, 'devices': all_entries}, f, ensure_ascii=False, indent=2)
except Exception:
    pass
