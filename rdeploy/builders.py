"""More languages built without a Dockerfile: PHP (incl. Laravel), Ruby (Rails, Rack), Rust, Java (Maven, Gradle) and .NET.

Each recipe makes a small production image that runs as a non-root user and listens on $PORT (8080 by default).
"""
from __future__ import annotations

import json
import re

HARDEN = "# Built by Ship. Runs as a non-root user.\n"


def _first(files: list[str], suffix: str, depth: int = 1) -> str:
    for p in sorted(files):
        if p.endswith(suffix) and p.count("/") < depth:
            return p
    return ""


def php(f, files, Stack):
    if not (f.exists("composer.json") or f.exists("index.php") or f.exists("public/index.php")):
        return None
    laravel = f.exists("artisan")
    docroot = "/var/www/html/public" if (laravel or f.exists("public/index.php")) else "/var/www/html"
    try:
        req = json.loads(f.read("composer.json") or "{}").get("require", {})
    except ValueError:
        req = {}
    m = re.search(r"(\d+\.\d+)", str(req.get("php", "")))
    pv = m.group(1) if m and m.group(1) in ("8.1", "8.2", "8.3", "8.4") else "8.3"
    composer = ""
    if f.exists("composer.json"):
        composer = ("COPY --from=composer:2 /usr/bin/composer /usr/bin/composer\n"
                    "RUN apt-get update && apt-get install -y --no-install-recommends unzip libzip-dev && docker-php-ext-install zip pdo_mysql "
                    "&& rm -rf /var/lib/apt/lists/*\n"
                    "COPY composer.* ./\nRUN composer install --no-dev --no-scripts --no-autoloader --prefer-dist --no-interaction\n")
    df = (HARDEN + f"FROM php:{pv}-apache\nWORKDIR /var/www/html\n{composer}COPY . .\n"
          + ("RUN composer dump-autoload --optimize --no-dev\n" if composer else "")
          + f"ENV APACHE_DOCUMENT_ROOT={docroot} PORT=8080\n"
          "RUN sed -ri 's!/var/www/html!${APACHE_DOCUMENT_ROOT}!g' /etc/apache2/sites-available/*.conf /etc/apache2/apache2.conf "
          "&& sed -ri 's/Listen 80/Listen 8080/' /etc/apache2/ports.conf && sed -ri 's/:80>/:8080>/' /etc/apache2/sites-available/*.conf "
          "&& a2enmod rewrite && chown -R www-data:www-data /var/www/html\n"
          + ("RUN mkdir -p storage bootstrap/cache && chown -R www-data:www-data storage bootstrap/cache\n" if laravel else "")
          + "USER www-data\nEXPOSE 8080\n")
    notes = ["Served by Apache with PHP " + pv + "."]
    if laravel:
        notes.append("Laravel needs APP_KEY (run php artisan key:generate --show) and your database settings under Environment.")
    return Stack("laravel" if laravel else "php", ("Laravel" if laravel else "PHP") + f" (PHP {pv})", "php", 8080, df, notes=notes)


def ruby(f, files, Stack):
    if not f.exists("Gemfile"):
        return None
    m = re.search(r"(\d+\.\d+)", f.read(".ruby-version") or "")
    rv = m.group(1) if m else "3.3"
    rails = f.exists("config/application.rb") or f.exists("bin/rails")
    if rails:
        cmd = '["sh", "-c", "bin/rails db:prepare 2>/dev/null; exec bin/rails server -b 0.0.0.0 -p ${PORT:-8080}"]'
        extra = "ENV RAILS_ENV=production RAILS_LOG_TO_STDOUT=1 RAILS_SERVE_STATIC_FILES=1\nRUN SECRET_KEY_BASE=dummy bin/rails assets:precompile 2>/dev/null || true\n"
    elif f.exists("config.ru"):
        cmd = '["sh", "-c", "exec bundle exec rackup -o 0.0.0.0 -p ${PORT:-8080}"]'
        extra = ""
    else:
        return Stack("unknown-ruby", "Ruby project with no web server", "ruby", None, None, found=False,
                     notes=["Add config.ru (Rack, Sinatra) or a Dockerfile."])
    df = (HARDEN + f"FROM ruby:{rv}-slim\nRUN apt-get update && apt-get install -y --no-install-recommends build-essential libpq-dev libyaml-dev git "
          "&& rm -rf /var/lib/apt/lists/*\nWORKDIR /app\nENV BUNDLE_WITHOUT=development:test BUNDLE_DEPLOYMENT=1 PORT=8080\n"
          "COPY Gemfile Gemfile.lock* ./\nRUN bundle install --jobs 4\nCOPY . .\n" + extra +
          "RUN useradd -m app && chown -R app /app\nUSER app\nEXPOSE 8080\n" f"CMD {cmd}\n")
    notes = [f"Ruby {rv}."]
    if rails:
        notes.append("Rails needs SECRET_KEY_BASE (bin/rails secret) and DATABASE_URL under Environment.")
    return Stack("rails" if rails else "rack", ("Rails" if rails else "Ruby (Rack)") + f" (Ruby {rv})", "ruby", 8080, df, notes=notes)


def rust(f, files, Stack):
    if not f.exists("Cargo.toml"):
        return None
    toml = f.read("Cargo.toml")
    if "[workspace]" in toml and "[package]" not in toml:
        return Stack("unknown-rust", "Rust workspace", "rust", None, None, found=False,
                     notes=["Pick the crate's folder as the app folder, or add a Dockerfile."])
    m = re.search(r'(?ms)^\[\[bin\]\].*?^name\s*=\s*"([A-Za-z0-9_-]+)"', toml) or \
        re.search(r'(?ms)^\[package\].*?^name\s*=\s*"([A-Za-z0-9_-]+)"', toml)
    name = m.group(1) if m else "app"
    df = (HARDEN + "FROM rust:1-slim AS build\nWORKDIR /src\nCOPY . .\nRUN cargo build --release --locked || cargo build --release\n\n"
          f"FROM debian:bookworm-slim\nRUN apt-get update && apt-get install -y --no-install-recommends ca-certificates && rm -rf /var/lib/apt/lists/* "
          f"&& useradd -m app\nCOPY --from=build /src/target/release/{name} /usr/local/bin/app\nENV PORT=8080\nUSER app\nEXPOSE 8080\n"
          'CMD ["/usr/local/bin/app"]\n')
    return Stack("rust", f"Rust ({name})", "rust", 8080, df, notes=["Release build. Your server should listen on 0.0.0.0 and the PORT variable."])


def java(f, files, Stack):
    maven = f.exists("pom.xml")
    gradle = f.exists("build.gradle") or f.exists("build.gradle.kts")
    if not (maven or gradle):
        return None
    src = (f.read("pom.xml") if maven else f.read("build.gradle") + f.read("build.gradle.kts"))
    m = re.search(r"<java\.version>(\d+)</java\.version>", src) or re.search(r"(?:languageVersion|JavaVersion\.VERSION_|sourceCompatibility\s*=\s*['\"]?)(\d{2})", src)
    jv = m.group(1) if m and m.group(1) in ("17", "21", "23", "25") else "21"
    spring = "spring-boot" in src or "springframework.boot" in src
    if maven:
        build = (f"FROM maven:3-eclipse-temurin-{jv} AS build\nWORKDIR /src\nCOPY pom.xml .\nRUN mvn -q -B dependency:go-offline || true\n"
                 "COPY . .\nRUN mvn -q -B -DskipTests package && cp $(ls target/*.jar | grep -v original | head -1) /app.jar\n")
    else:
        wrapper = f.exists("gradlew")
        g = "./gradlew" if wrapper else "gradle"
        build = (f"FROM gradle:8-jdk{jv} AS build\nWORKDIR /src\nCOPY . .\n"
                 + ("RUN chmod +x gradlew\n" if wrapper else "")
                 + f"RUN {g} --no-daemon -q {'bootJar' if spring else 'build'} -x test "
                 "&& cp $(ls build/libs/*.jar | grep -v plain | head -1) /app.jar\n")
    df = (HARDEN + build + f"\nFROM eclipse-temurin:{jv}-jre\nRUN useradd -m app\nCOPY --from=build /app.jar /app/app.jar\n"
          "ENV PORT=8080 SERVER_PORT=8080 JAVA_TOOL_OPTIONS=\"-XX:MaxRAMPercentage=75\"\nUSER app\nEXPOSE 8080\n"
          'CMD ["java", "-jar", "/app/app.jar"]\n')
    label = ("Spring Boot" if spring else "Java") + f" ({'Maven' if maven else 'Gradle'}, Java {jv})"
    return Stack("spring" if spring else "java", label, "java", 8080, df,
                 notes=["Uses about 75% of the memory limit for the Java heap. Give it at least 512 MB."])


def dotnet(f, files, Stack):
    proj = _first(files, ".csproj", depth=3)
    if not proj:
        return None
    m = re.search(r"<TargetFramework>net(\d+)\.0</TargetFramework>", f.read(proj))
    nv = m.group(1) if m and m.group(1) in ("6", "7", "8", "9", "10") else "8"
    df = (HARDEN + f"FROM mcr.microsoft.com/dotnet/sdk:{nv}.0 AS build\nWORKDIR /src\nCOPY . .\n"
          f"RUN dotnet publish \"{proj}\" -c Release -o /out\n\n"
          f"FROM mcr.microsoft.com/dotnet/aspnet:{nv}.0\nWORKDIR /app\nCOPY --from=build /out .\n"
          "ENV ASPNETCORE_URLS=http://+:8080 PORT=8080\nUSER app\nEXPOSE 8080\n"
          f'ENTRYPOINT ["dotnet", "{proj.rsplit("/", 1)[-1][:-7]}.dll"]\n')
    return Stack("dotnet", f".NET {nv}", "dotnet", 8080, df, notes=["ASP.NET Core on port 8080."])


ORDER = (php, ruby, rust, java, dotnet)


def detect_more(f, files, Stack):
    for fn in ORDER:
        st = fn(f, files, Stack)
        if st is not None:
            return st
    return None
