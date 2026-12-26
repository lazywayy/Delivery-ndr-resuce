# AWS Free Tier Deployment Guide (Single-Host EC2 + Docker Compose)

This guide deploys all 5 services (`postgres`, `api`, `streamlit_chat`, `streamlit_ops`, `caddy`) on a single EC2 instance to minimize cost (no RDS, no NAT Gateway, single public IP) and stay live for the full 1-month review window.

## 1. Pre-Provisioning Checklist
- Verify your AWS account's current Free Tier eligibility, credit rules, and remaining credit balance in **Billing & Cost Management → Free Tier**.
- Create a **Budget Alert** (e.g., \$5 and \$10 thresholds) with email notification before launching EC2.
- Choose a single region close to reviewers (e.g., `ap-south-1` Mumbai).
- Launch **1× Ubuntu 24.04 LTS** instance (`t3.small` or Free Tier eligible `t2.micro`/`t3.micro` with 2 GB swap).

## 2. Security Group Rules
| Type | Protocol | Port | Source | Purpose |
|------|----------|------|--------|---------|
| HTTP | TCP | 80 | `0.0.0.0/0` | Public web access (redirects to HTTPS when domain is set) |
| HTTPS | TCP | 443 | `0.0.0.0/0` | TLS public web access |
| SSH | TCP | 22 | `<your-ip>/32` | Admin access only |

## 3. Deploy
```bash
git clone <your-repo-url> ndr-rescue && cd ndr-rescue
bash deploy/aws/ec2_setup.sh
# Log out & back in so docker group takes effect
cp .env.example .env
# Edit .env: set strong POSTGRES_PASSWORD, TMS_API_KEY (once sandbox recovers), optional LLM_API_KEY
docker compose up -d --build
```

## 4. Enable HTTPS (Recommended)
1. Point an `A` record (or free DNS like DuckDNS) to the EC2 public IP.
2. Replace `:80` in `deploy/aws/Caddyfile` with your domain (e.g., `ndr.yourdomain.com`).
3. Reload Caddy: `docker compose restart caddy`.

## 5. Public URLs (Verify on Desktop & Mobile)
- Operations Dashboard: `https://<host>/`
- Customer Chat Simulator: `https://<host>/chat`
- FastAPI Health Check: `https://<host>/health`
- Swagger API Docs: `https://<host>/docs`
- Evaluation Endpoints:
  - `POST https://<host>/api/eval/conversations`
  - `POST https://<host>/api/eval/conversations/{id}/messages`

## 6. 1-Month Uptime Notes
- Every container uses `restart: unless-stopped`, so services auto-recover after reboots.
- Persistent Docker volumes (`pgdata`, `caddy_data`) protect database state and TLS certificates.
