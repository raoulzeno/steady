from datetime import datetime, time

def get_time_range():
    start_of_today = datetime.combine(datetime.now(), time.min)
    end_of_today = datetime.combine(datetime.now(), time.max)

    return start_of_today, end_of_today

def calculate_calories_protein(nutrition_data):
    calories = []
    proteins = []
    for element in nutrition_data:
        calories.append(element["calories_kcal"])
        proteins.append(element["protein_g"])

    current_calorie_consumption = sum(calories)
    current_protein_consumption = sum(proteins)

    return current_calorie_consumption, current_protein_consumption

