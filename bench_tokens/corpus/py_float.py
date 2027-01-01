import math
acc = 0.0
i = 1
while i <= 200000:
    acc += math.sqrt(i)
    i += 1
print(acc)
