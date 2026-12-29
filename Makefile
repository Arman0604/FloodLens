.PHONY: prepare bootstrap demo test reset contract check

bootstrap demo test reset contract check:
	python manage.py $@

prepare:
	python manage.py prepare $(if $(MANIFEST),--manifest "$(MANIFEST)")
