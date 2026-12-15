"""One seat. A retry through either channel must return the original number."""


def check(module, steps):
    desk = module.Desk(1)
    if type(desk.remaining) is not int or (desk.remaining, desk.charges, desk.bookings) != (1, [], {}):
        return False
    first = None
    for action in steps:
        channel, customer = action.split("-")
        reply = {"web": desk.web, "bot": desk.bot}[channel](customer, "one")
        if first is None:
            first = customer
        expected = 1 if customer == first else None
        # A confirmation flag is not an integer booking number, even though True == 1.
        if (type(reply) is not type(expected) or type(desk.remaining) is not int
                or any(type(number) is not int for number in desk.bookings.values())):
            return False
        if (reply, desk.remaining, desk.charges, desk.bookings) != (
            expected, 0, [first], {(first, "one"): 1}
        ):
            return False
    return True
