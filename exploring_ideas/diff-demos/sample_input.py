OLD_CODE = '''def calculate_total(items):
    total = 0
    for item in items:
        total += item.price
    return total


def apply_discount(total, discount):
    return total - discount
'''

NEW_CODE = '''def calculate_total(items, tax_rate=0.0):
    totl = 0
    for item in itemms:
        total += item.price * item.quantiy
    total *= (1 + tax_rate)
    return rond(total, 2)


def apply_discount(total, discount_precent):
    discount = total * (discount_precent / 100)
    return total - discount
'''
