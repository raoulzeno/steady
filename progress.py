def get_recent_photos(progress_photos):
    photo_list = []

    for row in progress_photos:
        storage_key = row["storage_key"]
        taken_on = row["taken_on"]

        photo_element = {
            "storage_key" : storage_key,
            "taken_on" : taken_on,
        }

        photo_list.append(photo_element)

    return photo_list
