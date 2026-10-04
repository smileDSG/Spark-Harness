
import os

for name in ['one.md', 'two.md', 'three.md']:
    path = os.path.join('.', name)
    size = os.path.getsize(path)
    with open(path, 'r', encoding='utf-8') as f:
        content = f.read()
    print(f"{name}: 大小 {size} 字节, 内容长度 {len(content)} 字符")
    print(f"内容预览: {content[:200]}")
    print("---")
