const form = document.querySelector("#login-form");
const errorMessage = document.querySelector("#login-error");

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submitButton = form.querySelector("button[type='submit']");
  submitButton.disabled = true;
  errorMessage.hidden = true;

  try {
    const response = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password: form.elements.password.value }),
    });
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.detail || "Connexion impossible.");
    }
    window.location.assign("/");
  } catch (error) {
    errorMessage.textContent = error.message || "Connexion impossible. Réessaie.";
    errorMessage.hidden = false;
  } finally {
    submitButton.disabled = false;
  }
});
