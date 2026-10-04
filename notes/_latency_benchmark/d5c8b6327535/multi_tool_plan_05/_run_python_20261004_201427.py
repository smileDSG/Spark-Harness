
# 读取 a.md 和 b.md 的完整内容
with open('a.md', 'r', encoding='utf-8') as f:
    a_content = f.read()

with open('b.md', 'r', encoding='utf-8') as f:
    b_content = f.read()

print("===== a.md 完整内容 =====")
print(a_content)
print("\n===== b.md 完整内容 =====")
print(b_content)
