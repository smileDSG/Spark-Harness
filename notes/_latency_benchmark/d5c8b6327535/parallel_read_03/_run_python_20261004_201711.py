
import os

for name in ['one.md', 'two.md', 'three.md']:
    path = os.path.join('.', name)
    size = os.path.getsize(path)
    print(f"{name}: {size} 字节")
