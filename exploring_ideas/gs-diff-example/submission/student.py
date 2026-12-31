import sys

name = sys.argv[1]
if name == "receipt":
    print("Order recieved\nApples 3\t1.50\nPeaches 2 2.00\nTotal: 3.05\nThank you!")
elif name == "table":
    for n in range(1, 61):
        print(n, "squared is", n * n + (n in (20, 23, 50)))
elif name == "markup":
    print("#include <stdio.h>\n<i>not bold</i> &amp; <script>alert(2)</script>")
elif name == "long":
    for n in range(1, 1201):
        print("line" if n < 900 else "wrong", n)
