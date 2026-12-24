# Fedora COPR runs this as root, in this repository: make -f .copr/Makefile srpm outdir=FOLDER
version := $(shell sed -n 's/^Version: *//p' packaging/signifer.spec)

srpm:
	dnf -y install git-core rpm-build
	git -c safe.directory='*' archive --prefix=signifer-$(version)/ -o /tmp/signifer-$(version).tar.gz HEAD
	rpmbuild -bs -D '_sourcedir /tmp' -D '_srcrpmdir $(outdir)' packaging/signifer.spec
