from glob import glob

from setuptools import find_packages, setup

package_name = "robochess"

setup(
    name=package_name,
    version="0.1.0",
    packages=find_packages(exclude=["test"]),
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        ("share/" + package_name + "/config", glob("config/*.yaml")),
        ("share/" + package_name + "/launch", glob("launch/*.py")),
    ],
    install_requires=["setuptools", "chess"],
    zip_safe=True,
    maintainer="RoboChess team",
    description="RoboChess: vision-guided autonomous chess player on a Techman TM5 arm.",
    license="Apache-2.0",
    entry_points={
        "console_scripts": [
            "robochess_cli = robochess.cli:main",
            "arm_smoke_test = robochess.arm_smoke_test:main",
            "wrist_test = robochess.wrist_test:main",
            "calibrate_board = robochess.calibrate_board:main",
            "read_tip = robochess.read_tip:main",
            "hover_test = robochess.hover_test:main",
            "pick_test = robochess.pick_test:main",
            "go_home = robochess.go_home:main",
            "auto_calibrate = robochess.auto_calibrate:main",
            "take_photo = robochess.take_photo:main",
            "robochess_server = robochess.server:main",
        ],
    },
)
