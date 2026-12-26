"""Start the Techman ROS 2 driver.

  ros2 launch robochess tm_driver.launch.py robot_ip:=<robot-ip>
"""
from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node


def generate_launch_description():
    robot_ip = LaunchConfiguration("robot_ip")
    return LaunchDescription([
        DeclareLaunchArgument("robot_ip"),
        Node(
            package="tm_driver",
            executable="tm_driver",
            output="screen",
            arguments=[["robot_ip:=", robot_ip]],
        ),
    ])
