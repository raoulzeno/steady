def calculate_muscle_mass(weight, bodyfat):
    fat_mass = weight * (bodyfat/100)
    return weight - fat_mass

def get_latest_metrics(measurements):
    metrics = [
        "weight_kg",
        "waist_cm", 
        "body_fat_pct",
        "muscle_mass_kg"
    ]

    return {
        metric: next(
            (
                m[metric]
                for m in measurements
                if m.get(metric) is not None
            ),
            None
        )
        for metric in metrics
    }