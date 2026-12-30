FROM nginx:alpine
RUN printf 'server { listen 521; root /usr/share/nginx/html; index index.html; }\n' > /etc/nginx/conf.d/default.conf
COPY index.html /usr/share/nginx/html/index.html
EXPOSE 521
