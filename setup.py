from setuptools import setup

setup(cffi_modules=["bindings/build.py:ffibuilder", "bindings/fat.py:ffibuilder"])
