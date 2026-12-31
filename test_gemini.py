import os

import litellm
from dotenv import load_dotenv


load_dotenv()

api_key = os.getenv("GEMINI_API_KEY")
if not api_key:
    raise RuntimeError("GEMINI_API_KEY est absente de l'environnement.")

response = litellm.completion(
    model="gemini/gemini-3.5-flash-lite",
    api_key=api_key,
    messages=[
        {
            "role": "user",
            "content": "Reponds uniquement par OK.",
        }
    ],
    temperature=0,
)

print("Réponse Gemini :")
print(response.choices[0].message.content)
