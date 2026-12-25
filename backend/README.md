# Field Compass - Backend

This directory contains the FastAPI backend for the Field Compass application.

## Setup and Running

### Prerequisites
- Python 3.11, the version CI and the Docker image use
- Docker (for containerized approach)

### Running Locally (without Docker)

1.  **Create a virtual environment:**
    ```bash
    python -m venv venv
    source venv/bin/activate  # On Windows, use `venv\Scripts\activate`
    ```

2.  **Install dependencies:**
    ```bash
    pip install -r requirements.txt
    ```

3.  **Run the server:**
    The application is located in the `main.py` file inside the current directory (`backend`). To run it with Uvicorn:
    ```bash
    uvicorn main:app --reload
    ```
    The `--reload` flag makes the server restart after code changes.

4.  **Access the API:**
    The API will be available at `http://127.0.0.1:8000`.
    Interactive documentation (Swagger UI) is available at `http://127.0.0.1:8000/docs`.

The API needs a database and the variables in `.env.example`: [DEVELOPMENT.md](../DEVELOPMENT.md) covers both.

### Running with Docker

Use Docker Compose from the repository root, which also starts the database, Redis and the worker: see the quick start in the [main README](../README.md).
