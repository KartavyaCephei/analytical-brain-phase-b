# Cephei UI preview

Use a Node.js version supported by Vite 8 and npm. From the extracted folder, run:

    cd frontend
    npm ci
    npm run dev:mocks -- --host 127.0.0.1 --port 5186

- Q&A: http://127.0.0.1:5186/questions?stage=published#home
- Q&A answer and Evidence: http://127.0.0.1:5186/questions?stage=published#answer
- Onboarding: http://127.0.0.1:5186/onboarding/company?stage=company
- Live onboarding analysis: http://127.0.0.1:5186/onboarding/working?stage=understanding&demo=agents

This preview uses sample data and runs without a backend.