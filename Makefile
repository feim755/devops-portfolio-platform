CLUSTER ?= platform
NS      ?= platform
URL     ?= http://localhost:8080
AWS_CONTEXT ?= zapishi
SSH_KEY ?= $(HOME)/.ssh/zapishi-aws
SERVER_IP = $(shell terraform -chdir=infra/platform output -raw public_ip)
INGRESS_NGINX = https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.10.1/deploy/static/provider/kind/deploy.yaml

.PHONY: help up down cluster ingress images secret deploy aws-check aws-deploy aws-https backup-now backup-verify backup-status monitor-status cw-agent-install monitoring traffic chaos-db chaos-stop argocd smoke smoke-reminder remind mail

help:
	@echo "make up          create the kind cluster, ingress, images, secret and deploy the chart"
	@echo "make smoke       call the API through the ingress (incl. an email reminder)"
	@echo "make remind      run the reminder job now (instead of waiting for the schedule)"
	@echo "make mail        open the fake mailbox (Mailpit) at http://localhost:8025"
	@echo "make aws-deploy  deploy to the AWS server (needs the SSH tunnel and KUBECONFIG, see infra/README.md)"
	@echo "make aws-https   turn on Let's Encrypt in the server's Traefik (ACME=staging|production)"
	@echo "make backup-now  AWS: run the database backup now (instead of waiting for 02:17 UTC)"
	@echo "make backup-verify AWS: download the newest backup and test-restore it on this Mac (needs Docker)"
	@echo "make monitor-status AWS: the state of all zapishi alarms and the metrics the server agent sends"
	@echo "make cw-agent-install AWS: install the CloudWatch agent on the server (memory and disk metrics)"
	@echo "make monitoring  install Prometheus, Alertmanager and Grafana (kube-prometheus-stack)"
	@echo "make traffic     send requests for ~2 minutes so the dashboard has data"
	@echo "make chaos-db    incident drill: stop PostgreSQL (make chaos-stop restores it)"
	@echo "make argocd      install ArgoCD and register the platform Application"
	@echo "make down        delete the cluster"

up: cluster ingress images secret deploy

cluster:
	kind create cluster --config k8s/kind/kind-config.yaml

ingress:
	kubectl apply -f $(INGRESS_NGINX)
	kubectl wait --namespace ingress-nginx --for=condition=ready pod \
		--selector=app.kubernetes.io/component=controller --timeout=180s

images:
	docker build -t platform-auth:dev ./app_auth
	docker build -t platform-data:dev ./app_data
	docker build -t platform-booking:dev ./app_booking
	docker build -t platform-reminder:dev ./app_reminder
	docker build -t platform-backup:dev ./app_backup
	docker build -t platform-web:dev ./web
	kind load docker-image platform-auth:dev platform-data:dev platform-booking:dev platform-reminder:dev platform-backup:dev platform-web:dev --name $(CLUSTER)

# Creates the database, token-signing and database-role Secrets once, with random values.
# Never stored in git. Run it before deploying a version that needs a new Secret.
secret:
	kubectl create namespace $(NS) --dry-run=client -o yaml | kubectl apply -f -
	kubectl -n $(NS) get secret platform-db >/dev/null 2>&1 || \
		kubectl -n $(NS) create secret generic platform-db \
			--from-literal=POSTGRES_DB=devops_db \
			--from-literal=POSTGRES_USER=devops_user \
			--from-literal=POSTGRES_PASSWORD=$$(openssl rand -hex 16)
	kubectl -n $(NS) get secret platform-jwt >/dev/null 2>&1 || \
		kubectl -n $(NS) create secret generic platform-jwt \
			--from-literal=JWT_SECRET=$$(openssl rand -hex 32)
	kubectl -n $(NS) get secret platform-booking-db >/dev/null 2>&1 || \
		kubectl -n $(NS) create secret generic platform-booking-db \
			--from-literal=BOOKING_DB_PASSWORD=$$(openssl rand -hex 24)
	kubectl -n $(NS) get secret platform-reminder-db >/dev/null 2>&1 || \
		kubectl -n $(NS) create secret generic platform-reminder-db \
			--from-literal=REMINDER_DB_PASSWORD=$$(openssl rand -hex 24)
	kubectl -n $(NS) get secret platform-backup-db >/dev/null 2>&1 || \
		kubectl -n $(NS) create secret generic platform-backup-db \
			--from-literal=BACKUP_DB_PASSWORD=$$(openssl rand -hex 24)

deploy:
	helm upgrade --install platform k8s/helm/platform \
		--namespace $(NS) --wait --timeout 3m $(HELM_ARGS)

# Refuses to continue unless kubectl points at the AWS server. Secrets and deploys go to
# whatever cluster kubectl currently uses, and mixing up two clusters is an easy mistake.
aws-check:
	@test "$$(kubectl config current-context 2>/dev/null)" = "$(AWS_CONTEXT)" || { \
		echo "kubectl points to '$$(kubectl config current-context 2>/dev/null)', not '$(AWS_CONTEXT)'."; \
		echo "Open the SSH tunnel in another window, then run: export KUBECONFIG=~/.kube/zapishi-k3s.yaml"; \
		exit 1; }
	@kubectl get nodes >/dev/null || { echo "The cluster does not answer: is the SSH tunnel open?"; exit 1; }

# Deploys the images published by CI (values-ghcr.yaml) to the AWS server.
aws-deploy: aws-check secret
	$(MAKE) --no-print-directory deploy HELM_ARGS="-f k8s/helm/platform/values-ghcr.yaml -f k8s/helm/platform/values-aws.yaml"

# Turns on Let's Encrypt in Traefik. ACME=staging (default) gives an untrusted test certificate;
# when that works, run `make aws-https ACME=production` for the real one.
ACME ?= staging
aws-https: aws-check
	@case "$(ACME)" in \
		staging) CA=https://acme-staging-v02.api.letsencrypt.org/directory ;; \
		production) CA=https://acme-v02.api.letsencrypt.org/directory ;; \
		*) echo "ACME must be staging or production"; exit 1 ;; esac; \
	sed "s|__ACME_CA__|$$CA|" k8s/aws/traefik-https.yaml | kubectl apply -f - && \
	echo "Traefik restarts with the $(ACME) Let's Encrypt server. Watch: kubectl -n kube-system logs deploy/traefik -f"

# Runs the backup job right now (on the AWS server) and shows its log.
backup-now: aws-check
	@job=backup-manual-$$(date +%s); \
	kubectl -n $(NS) create job $$job --from=cronjob/platform-backup && \
	kubectl -n $(NS) wait --for=condition=complete job/$$job --timeout=300s; \
	status=$$?; kubectl -n $(NS) logs job/$$job; exit $$status

# Downloads the newest backup from S3 and restores it into a throw-away PostgreSQL in
# Docker on this Mac: a backup nobody has restored is only a hope.
backup-verify:
	./scripts/verify_backup.sh

# The backup watchdog in AWS: the alarm state and the last backups it recorded.
# OK = a backup arrived in the last 26 hours. Needs your AWS credentials, not kubectl.
backup-status:
	@aws --no-cli-pager cloudwatch describe-alarms --region eu-north-1 --alarm-names zapishi-no-backup-for-26h \
		--query 'MetricAlarms[].[AlarmName,StateValue]' --output text
	@aws dynamodb scan --region eu-north-1 --table-name zapishi-backup-history \
		--query 'Items[].[created_at.S,size_bytes.N,object_key.S]' --output text | sort -r | head -n 7

# The server monitoring in AWS: the state of every zapishi alarm, and the metrics that the
# CloudWatch agent on the server has sent (empty until the agent is installed).
monitor-status:
	@aws --no-cli-pager cloudwatch describe-alarms --region eu-north-1 --alarm-name-prefix zapishi- \
		--query 'MetricAlarms[].[AlarmName,StateValue]' --output text
	@echo "agent metrics:"
	@aws --no-cli-pager cloudwatch list-metrics --region eu-north-1 --namespace Zapishi/Server --output text

# Installs the CloudWatch agent on the server over SSH (the script checks Amazon's signature).
cw-agent-install:
	scp -i $(SSH_KEY) infra/platform/cloudwatch-agent.json scripts/install_cloudwatch_agent.sh ubuntu@$(SERVER_IP):/tmp/
	ssh -i $(SSH_KEY) ubuntu@$(SERVER_IP) 'sudo bash /tmp/install_cloudwatch_agent.sh /tmp/cloudwatch-agent.json'

# Prometheus, Alertmanager and Grafana. The control-plane scrapers and node
# exporter are disabled because they do not work (or only add noise) on kind.
# The chart's own ServiceMonitor, alerts and dashboard switch on by themselves
# once the Prometheus Operator CRDs exist, so we only need to re-sync it.
monitoring:
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
	helm repo update
	helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
		--namespace monitoring --create-namespace \
		--set prometheus.prometheusSpec.serviceMonitorSelectorNilUsesHelmValues=false \
		--set prometheus.prometheusSpec.ruleSelectorNilUsesHelmValues=false \
		--set kubeControllerManager.enabled=false \
		--set kubeScheduler.enabled=false \
		--set kubeEtcd.enabled=false \
		--set kubeProxy.enabled=false \
		--set nodeExporter.enabled=false \
		--wait --timeout 8m
	@if kubectl -n argocd get application platform >/dev/null 2>&1; then \
		kubectl -n argocd annotate application platform argocd.argoproj.io/refresh=hard --overwrite; \
	else \
		$(MAKE) deploy; \
	fi
	@echo "Grafana:       kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80   (http://localhost:3000, user admin)"
	@echo "Password:      kubectl -n monitoring get secret monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d"
	@echo "Prometheus:    kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-prometheus 9090:9090"
	@echo "Alertmanager:  kubectl -n monitoring port-forward svc/monitoring-kube-prometheus-alertmanager 9093:9093"

# Generates traffic for about two minutes so the dashboard has data to show.
traffic:
	@echo "Sending requests to $(URL) ..."
	@i=0; while [ $$i -lt 400 ]; do \
		curl -s -o /dev/null -X POST $(URL)/api/v1/auth/login; \
		curl -s -o /dev/null $(URL)/api/v1/data/items; \
		i=$$((i+1)); sleep 0.3; \
	done; echo done

# Incident drill: take PostgreSQL down. ArgoCD self-heal is switched off first,
# otherwise it would bring the database back within seconds.
chaos-db:
	-kubectl -n argocd patch application platform --type merge -p '{"spec":{"syncPolicy":{"automated":{"selfHeal":false,"prune":true}}}}'
	kubectl -n $(NS) scale statefulset platform-postgres --replicas=0
	@echo "PostgreSQL is down. Watch the Grafana dashboard and the alerts, then run: make chaos-stop"

chaos-stop:
	kubectl -n $(NS) scale statefulset platform-postgres --replicas=1
	-kubectl -n argocd patch application platform --type merge -p '{"spec":{"syncPolicy":{"automated":{"selfHeal":true,"prune":true}}}}'
	@echo "PostgreSQL restored, self-heal back on."

argocd:
	kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f -
	kubectl apply -n argocd --server-side -f https://raw.githubusercontent.com/argoproj/argo-cd/v2.11.3/manifests/install.yaml
	kubectl -n argocd rollout status deploy/argocd-server --timeout=300s
	kubectl apply -f argocd/application.yaml
	@echo "UI:       kubectl -n argocd port-forward svc/argocd-server 8081:443  (https://localhost:8081)"
	@echo "Password: kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d"

smoke:
	@set -e; \
	EMAIL="smoke-$$(date +%s)@example.com"; \
	curl -fsS --retry 15 --retry-delay 3 --retry-connrefused -X POST \
		-H 'Content-Type: application/json' \
		-d "{\"company\":\"Smoke Co\",\"email\":\"$$EMAIL\",\"password\":\"correct-horse-battery\"}" \
		$(URL)/api/v1/auth/register; echo; \
	TOKEN=$$(curl -fsS -X POST -H 'Content-Type: application/json' \
		-d "{\"email\":\"$$EMAIL\",\"password\":\"correct-horse-battery\"}" \
		$(URL)/api/v1/auth/login | python3 -c 'import sys, json; print(json.load(sys.stdin)["token"])'); \
	curl -fsS -H "Authorization: Bearer $$TOKEN" $(URL)/api/v1/auth/me; echo; \
	if curl -fsS -H 'Authorization: Bearer garbage' $(URL)/api/v1/auth/me >/dev/null 2>&1; then \
		echo "a garbage token was accepted"; exit 1; fi; \
	AUTH="Authorization: Bearer $$TOKEN"; JSON='Content-Type: application/json'; \
	curl -fsS --retry 15 --retry-delay 3 --retry-connrefused -H "$$AUTH" $(URL)/api/v1/booking/services; echo; \
	SVC=$$(curl -fsS -X POST -H "$$AUTH" -H "$$JSON" -d '{"name":"Haircut","duration_min":30,"price_cents":2500}' $(URL)/api/v1/booking/services | python3 -c 'import sys, json; print(json.load(sys.stdin)["id"])'); \
	echo "service $$SVC created"; \
	EMAIL2="smoke2-$$(date +%s)@example.com"; \
	curl -fsS -X POST -H "$$JSON" -d "{\"company\":\"Other Co\",\"email\":\"$$EMAIL2\",\"password\":\"correct-horse-battery\"}" $(URL)/api/v1/auth/register >/dev/null; \
	TOKEN2=$$(curl -fsS -X POST -H "$$JSON" -d "{\"email\":\"$$EMAIL2\",\"password\":\"correct-horse-battery\"}" $(URL)/api/v1/auth/login | python3 -c 'import sys, json; print(json.load(sys.stdin)["token"])'); \
	SEEN=$$(curl -fsS -H "Authorization: Bearer $$TOKEN2" $(URL)/api/v1/booking/services); \
	if [ "$$SEEN" != "[]" ]; then echo "tenant isolation broken, second company sees: $$SEEN"; exit 1; fi; \
	echo "isolation ok: the second company sees no services"; \
	$(MAKE) --no-print-directory smoke-reminder TOKEN="$$TOKEN" SVC="$$SVC"; \
	curl -fsS --retry 15 --retry-delay 3 --retry-connrefused $(URL)/api/v1/data/metrics; echo; \
	curl -fsS -X POST -H 'Content-Type: application/json' -d '{"name":"k8s-check"}' $(URL)/api/v1/data/items; echo; \
	curl -fsS $(URL)/api/v1/data/items; echo

# Used by `make smoke`: book an appointment in 3 hours for a customer with an
# email address, run the reminder job once, and look for the email in Mailpit.
smoke-reminder:
	@set -e; \
	AUTH="Authorization: Bearer $(TOKEN)"; JSON='Content-Type: application/json'; \
	TO="client-$$(date +%s)@example.com"; \
	CUST=$$(curl -fsS -X POST -H "$$AUTH" -H "$$JSON" -d "{\"name\":\"Ana\",\"email\":\"$$TO\"}" $(URL)/api/v1/booking/customers | python3 -c 'import sys, json; print(json.load(sys.stdin)["id"])'); \
	WHEN=$$(python3 -c 'import datetime; print((datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)).isoformat())'); \
	curl -fsS -X POST -H "$$AUTH" -H "$$JSON" -d "{\"service_id\":\"$(SVC)\",\"customer_id\":\"$$CUST\",\"starts_at\":\"$$WHEN\"}" $(URL)/api/v1/booking/appointments; echo; \
	JOB=smoke-remind-$$(date +%s); \
	kubectl -n $(NS) create job $$JOB --from=cronjob/platform-reminder; \
	kubectl -n $(NS) wait --for=condition=complete job/$$JOB --timeout=120s || { kubectl -n $(NS) logs job/$$JOB; exit 1; }; \
	kubectl -n $(NS) logs job/$$JOB; \
	kubectl get --raw "/api/v1/namespaces/$(NS)/services/platform-mailpit:8025/proxy/api/v1/messages" \
		| python3 -c "import sys, json; m = json.load(sys.stdin)['messages']; sys.exit(0 if any(a['Address'] == '$$TO' for x in m for a in x['To']) else 1)" \
		|| { echo "no reminder email for $$TO in Mailpit"; exit 1; }; \
	echo "reminder ok: the email to $$TO arrived in Mailpit"

# Run the reminder job right now instead of waiting for the schedule.
remind:
	@JOB=remind-manual-$$(date +%s); \
	kubectl -n $(NS) create job $$JOB --from=cronjob/platform-reminder; \
	kubectl -n $(NS) wait --for=condition=complete job/$$JOB --timeout=120s; \
	kubectl -n $(NS) logs job/$$JOB

mail:
	@echo "Fake mailbox: http://localhost:8025   (Ctrl+C to stop)"
	kubectl -n $(NS) port-forward svc/platform-mailpit 8025:8025

down:
	kind delete cluster --name $(CLUSTER)
