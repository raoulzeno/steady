
const days = document.querySelectorAll(".day-log");
const previous = document.getElementById("previous-day");
const next = document.getElementById("next-day");
const dateLabel = document.getElementById("current-date");

let currentIndex = days.length - 1;

function showDay(index) {
    days[currentIndex].hidden = true;

    currentIndex = index;

    days[currentIndex].hidden = false;

    dateLabel.textContent = days[currentIndex].dataset.date;

    previous.disabled = currentIndex === 0;
    next.disabled = currentIndex === days.length - 1;
}

previous.addEventListener("click", () => {
    if (currentIndex > 0) {
        showDay(currentIndex - 1);
    }
});

next.addEventListener("click", () => {
    if (currentIndex < days.length - 1) {
        showDay(currentIndex + 1);
    }
});
