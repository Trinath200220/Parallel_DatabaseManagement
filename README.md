# High-Availability Dual-Database Parallel System

A FastAPI and PostgreSQL web application providing **simultaneous parallel data synchronization** and **zero-downtime automatic failover** across two separate PostgreSQL database servers.

---

## 1. Database Servers Configuration

| Node | Host | Port | Database | User | Role |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Site A** | `132.154.154.202` | `5432` | `demobariflo_db` | `demobariflo` | Primary (Remote) |
| **Site B** | `192.168.1.206` | `5432` | `siteb_database` | `siteb_user` | Secondary / Failover (Local) |

---

## 2. Project Structure

```
parallel-login/
├── app/
│   ├── main.py          # FastAPI application, REST endpoints, and auth handlers
│   ├── database.py      # Dual connection pools, failover logic, parallel queries, and sync engine
│   ├── models.py        # SQLAlchemy models for accounts, users, and login audit logs
│   ├── security.py      # Bcrypt password hashing and JWT access token handling
│   ├── static/
│   │   ├── style.css    # Modern glassmorphism UI styling
│   │   └── script.js    # Client-side real-time polling, parallel data visualizer, and failover triggers
│   └── templates/
│       ├── login.html   # Login & registration page with live dual-database health banner
│       └── dashboard.html # High-availability telemetry, side-by-side data tables, and failover switch
├── .env                 # Environment variables and connection strings
└── requirements.txt     # Python dependencies
```

---

## 3. Core Capabilities

### A. "At-a-Time Receive Data from Both Databases"
- **Simultaneous Parallel Query**: Executes asynchronous, multi-threaded queries against Site A and Site B concurrently.
- **Side-by-Side Data Comparison**: The dashboard streams live data from both databases in real time, validating data consistency and reporting discrepancies.
- **Concurrent Dual-Write**: On user registration or data mutation, commits are submitted in parallel to both Site A and Site B.

### B. "When One Database Stops, Run Using Another Database"
- **Transparent Read Failover**: All read operations target the active primary node. If Site A times out or becomes unreachable, the request instantly and automatically reroutes to Site B without returning an error to the user.
- **Resilient Write Handling**: If one database node is down, the operation commits to the online database, marks the transaction as successful, logs the degraded node, and queues synchronization.
- **Automatic Recovery**: The background monitor pings both databases every 5 seconds. When a downed database recovers, the cluster detects recovery, logs the event, and resumes dual-active redundancy.
- **Zero-Risk Failover Simulation**: In the dashboard, click **"Disconnect Site A"** or **"Disconnect Site B"** to simulate server outages and watch failover routing live in action!

---

## 4. Running the Application

### 1. Install Dependencies
```bash
pip install -r requirements.txt
```

### 2. Start the Server (Local)
```bash
python3 -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

---

## 5. Running with Docker & Docker Compose

You can build and run the entire application containerized using Docker and Docker Compose.

### Build and Start Containers
```bash
docker compose up -d --build
```

### View Live Application Logs
```bash
docker compose logs -f
```

### Check Container Health Status
```bash
docker compose ps
```

### Stop Containers
```bash
docker compose down
```

---

## 6. Accessing the Application
- **URL**: `http://localhost:8000` or `http://<your-ip>:8000`
- **Default Seeded Admin**:
  - **Email**: `admin@bariflo.com`
  - **Password**: `Bariflo@2401`

# two-database
# Parallel_DatabaseManagement
