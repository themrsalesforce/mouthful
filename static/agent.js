"use strict";
const approval = document.querySelector("#approval");
if (approval) approval.textContent = approval.href;

const dayForm = document.querySelector("#day-form");
if (dayForm) {
  const mealForm = document.querySelector("#meal-form");
  const feedback = document.querySelector("#feedback");
  const headers = {"X-Journal-Agent": "1"};
  async function result(response) {
    const data = await response.json();
    if (!response.ok) throw new Error(data.error?.message || "Unable to open the journal.");
    return data;
  }
  async function readDay() {
    const day = dayForm.elements.date.value || "today";
    const data = await result(await fetch("/v1/days/" + day, {headers}));
    dayForm.elements.date.value = data.date;
    document.querySelector("#day").textContent = [data.date + " · " + data.totals.eaten_kcal + " kcal",
      "Protein " + data.totals.protein_g + " g · Carbs " + data.totals.carbs_g + " g · Fat " + data.totals.fat_g + " g",
      ...data.meals.map(meal => meal.name + " · " + meal.kcal + " kcal")].join("\n");
  }
  dayForm.onsubmit = event => {
    event.preventDefault();
    readDay().catch(error => { feedback.textContent = error.message; });
  };
  let retryId = crypto.randomUUID();
  function resetRetry() { retryId = crypto.randomUUID(); }
  mealForm.oninput = resetRetry;
  dayForm.oninput = resetRetry;
  mealForm.onsubmit = async event => {
    event.preventDefault();
    const button = mealForm.querySelector("button");
    button.disabled = true;
    try {
      const fields = new FormData(mealForm);
      const photo = fields.get("photo");
      fields.delete("photo");
      const meal = Object.fromEntries(fields);
      for (const key of ["kcal", "protein_g", "carbs_g", "fat_g"]) meal[key] = Number(meal[key]);
      meal.status = "confirmed";
      if (dayForm.elements.date.value) meal.date = dayForm.elements.date.value;
      const body = new FormData();
      body.append("meal", JSON.stringify(meal));
      if (photo.size) body.append("photo", photo);
      await result(await fetch("/v1/meals", {method:"POST", body, headers:{...headers, "Idempotency-Key":retryId}}));
      mealForm.reset();
      resetRetry();
      feedback.textContent = "Meal saved.";
      await readDay();
    } catch (error) { feedback.textContent = error.message; }
    finally { button.disabled = false; }
  };
  readDay().catch(error => { feedback.textContent = error.message; });
}
