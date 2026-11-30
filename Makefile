CLUSTER ?= platform
NS      ?= platform
URL     ?= http://localhost:8080
INGRESS_NGINX = https://raw.githubusercontent.com/kubernetes/ingress-nginx/controller-v1.10.1/deploy/static/provider/kind/deploy.yaml

.PHONY: help up down cluster ingress images secret deploy monitoring argocd smoke

help:
	@echo "make up          create the kind cluster, ingress, images, secret and deploy the chart"
	@echo "make smoke       call the API through the ingress"
	@echo "make monitoring  install Prometheus + Grafana (kube-prometheus-stack)"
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
	kind load docker-image platform-auth:dev platform-data:dev --name $(CLUSTER)

# Creates the database Secret once, with a random password. Never stored in git.
secret:
	kubectl create namespace $(NS) --dry-run=client -o yaml | kubectl apply -f -
	kubectl -n $(NS) get secret platform-db >/dev/null 2>&1 || \
		kubectl -n $(NS) create secret generic platform-db \
			--from-literal=POSTGRES_DB=devops_db \
			--from-literal=POSTGRES_USER=devops_user \
			--from-literal=POSTGRES_PASSWORD=$$(openssl rand -hex 16)

deploy:
	helm upgrade --install platform k8s/helm/platform \
		--namespace $(NS) --wait --timeout 3m $(HELM_ARGS)

monitoring:
	helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
	helm repo update
	helm upgrade --install monitoring prometheus-community/kube-prometheus-stack \
		--namespace monitoring --create-namespace \
		--set prometheus.prometheusSpec.serviceMonitorSelectorNilUsesHelmValues=false \
		--wait --timeout 8m
	$(MAKE) deploy HELM_ARGS="--set metrics.serviceMonitor.enabled=true"
	@echo "Grafana:    kubectl -n monitoring port-forward svc/monitoring-grafana 3000:80"
	@echo "Password:   kubectl -n monitoring get secret monitoring-grafana -o jsonpath='{.data.admin-password}' | base64 -d"

argocd:
	kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f -
	kubectl apply -n argocd --server-side -f https://raw.githubusercontent.com/argoproj/argo-cd/v2.11.3/manifests/install.yaml
	kubectl -n argocd rollout status deploy/argocd-server --timeout=300s
	kubectl apply -f argocd/application.yaml
	@echo "UI:       kubectl -n argocd port-forward svc/argocd-server 8081:443  (https://localhost:8081)"
	@echo "Password: kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d"

smoke:
	curl -fsS --retry 15 --retry-delay 3 --retry-connrefused -X POST $(URL)/api/v1/auth/login
	@echo
	curl -fsS --retry 15 --retry-delay 3 --retry-connrefused $(URL)/api/v1/data/metrics
	@echo
	curl -fsS -X POST -H 'Content-Type: application/json' -d '{"name":"k8s-check"}' $(URL)/api/v1/data/items
	@echo
	curl -fsS $(URL)/api/v1/data/items
	@echo

down:
	kind delete cluster --name $(CLUSTER)
