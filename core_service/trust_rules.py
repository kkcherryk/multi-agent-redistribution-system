"""Operational trust policy. Values are points, time thresholds are minutes."""
LEVELS = ((90, "Excellent", .5), (75, "Good", 1), (60, "Reliable", 2),
          (40, "Moderate", 3), (20, "Low", 4), (0, "Critical", 5))
BONUSES = {5: 2, 10: 3, 20: 5}
PENALTIES = {
    "restaurant": {"spoiled": 15, "contaminated": 20, "expired_food": 15,
                   "short_quantity": 5, "misleading_listing": 8, "wrong_diet": 10,
                   "unavailable": 8, "restaurant_cancelled": 5, "closed": 8,
                   "preparation_delay": 3, "fraud": 25},
    "ngo": {"late_5": 2, "late_10": 5, "late_over_20": 8, "no_show": 10,
            "pickup_cancelled": 5, "negligent_expiry": 12, "mishandling": 15,
            "false_complaint": 15, "false_delivery": 20},
}


def late_code(minutes):
    if minutes > 20:
        return "late_over_20"
    if minutes >= 10:
        return "late_10"
    if minutes >= 5:
        return "late_5"
    return None


def level(score):
    return next(name for floor, name, _ in LEVELS if score >= floor)


def reward(score):
    return 0 if score >= 100 else next(value for floor, _, value in LEVELS if score >= floor)


def step(score, streak, role, decision):
    if decision == "success":
        streak += 1
        bonus = BONUSES.get(streak, 0)
        return round(min(100, score + reward(score) + bonus), 2), streak, bonus
    if decision in PENALTIES[role]:
        return round(max(0, score - PENALTIES[role][decision]), 2), 0, 0
    return score, streak, 0
