# Образ Blender для интеграционных тестов CI

Локальная проверка использовала `agentos-sandbox:3d-assets`. На чистом runner
workflow собирает только базовый `agentos-sandbox:3d`. Владельцу нужно
добавить следующий шаг после загрузки базового образа в локальный Docker.

```diff
diff --git a/.github/workflows/ci.yml b/.github/workflows/ci.yml
--- a/.github/workflows/ci.yml
+++ b/.github/workflows/ci.yml
@@ -106,6 +106,8 @@ jobs:
           push: false
           cache-from: type=gha,scope=sandbox-3d
           cache-to: type=gha,mode=max,scope=sandbox-3d
+      - name: Собрать расширение Blender для персонажей
+        run: docker build -f sandbox/Dockerfile.3d-assets -t agentos-sandbox:3d-assets sandbox
       - name: Освободить место после сборки образов
         run: |
           set -o pipefail
```
