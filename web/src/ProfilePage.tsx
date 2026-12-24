import { useState, type FormEvent } from "react";
import { messageOf, type Api } from "./api";
import { ALLERGENS, CITIES, DIETS, type Profile } from "./types";

interface Props {
  api: Api;
  profile: Profile;
  onSaved: (profile: Profile) => void;
}

export function ProfilePage({ api, profile, onSaved }: Props) {
  const [address, setAddress] = useState(profile.address ?? "");
  const [city, setCity] = useState(profile.city ?? "");
  const [diet, setDiet] = useState(profile.diet ?? "");
  const [allergens, setAllergens] = useState(profile.allergens);
  const [budget, setBudget] = useState(profile.budget?.toString() ?? "");
  const [state, setState] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    setState("saving");
    setError("");
    try {
      onSaved(
        await api.saveProfile({
          address: address.trim() || null,
          city: city || null,
          diet: diet || null,
          allergens,
          budget: budget === "" ? null : Number(budget),
        }),
      );
      setState("saved");
    } catch (reason) {
      setError(messageOf(reason));
      setState("idle");
    }
  }

  return (
    <main className="page">
      <form className="card profile" onSubmit={submit} onChange={() => setState("idle")}>
        <h1>Your profile</h1>
        <p className="muted">Genie follows this for every search and order.</p>

        <label>
          City
          <select required value={city} onChange={(e) => setCity(e.target.value)}>
            <option value="" disabled>
              Choose your city
            </option>
            {CITIES.map((name) => (
              <option key={name}>{name}</option>
            ))}
          </select>
        </label>

        <label>
          Delivery address
          <textarea
            rows={2}
            maxLength={500}
            autoComplete="street-address"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
          />
        </label>

        <fieldset>
          <legend>Diet</legend>
          <div className="choices">
            {[...DIETS, { value: "", label: "No preference" }].map(({ value, label }) => (
              <label key={value} className="choice">
                <input
                  type="radio"
                  name="diet"
                  checked={diet === value}
                  onChange={() => setDiet(value)}
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>

        <fieldset>
          <legend>Allergens to avoid</legend>
          <div className="choices">
            {ALLERGENS.map(({ value, label }) => (
              <label key={value} className="choice">
                <input
                  type="checkbox"
                  checked={allergens.includes(value)}
                  onChange={(e) =>
                    setAllergens(
                      e.target.checked
                        ? [...allergens, value]
                        : allergens.filter((name) => name !== value),
                    )
                  }
                />
                {label}
              </label>
            ))}
          </div>
        </fieldset>

        <label>
          Budget in ₹ (optional)
          <input
            type="number"
            inputMode="numeric"
            min={0}
            max={1000000}
            step={1}
            value={budget}
            onChange={(e) => setBudget(e.target.value)}
          />
        </label>

        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button type="submit" className="primary" disabled={state === "saving"}>
            {state === "saving" && <span className="spinner" />}
            {state === "saving" ? "Saving…" : "Save profile"}
          </button>
          <span role="status">
            {state === "saved" && (
              <>
                Saved. <a href="#chat">Start ordering</a>
              </>
            )}
          </span>
        </div>
      </form>
    </main>
  );
}
