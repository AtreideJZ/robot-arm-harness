"""Render a second, verified MuJoCo rollout from logged controls, never keyframes."""
import gymnasium as gym
import mujoco
import numpy as np

from arm import ENV_ID
from harness.fetch import reset_fetch

WIDTH, HEIGHT = 1040, 720
SAMPLES = 5  # 20 physics ticks per environment step -> one picture every four ticks


def camera(azimuth, elevation, distance, lookat):
    cam = mujoco.MjvCamera()
    mujoco.mjv_defaultCamera(cam)
    cam.lookat[:] = lookat
    cam.distance = distance
    cam.azimuth = azimuth
    cam.elevation = elevation
    return cam


def studio(model):
    # Presentation-only changes on a separate model. No physics modifications.
    model.vis.global_.offwidth = WIDTH
    model.vis.global_.offheight = HEIGHT
    model.vis.quality.shadowsize = 2048
    model.light_castshadow[:] = 1
    model.light_dir[0] = [.22, .15, -1]
    model.light_pos[0] = [1, .4, 2]
    model.light_diffuse[0] = [.50, .50, .53]
    model.light_ambient[0] = [.10, .10, .10]
    model.vis.headlight.diffuse[:] = .39
    model.vis.headlight.ambient[:] = .38
    model.vis.headlight.specular[:] = .20
    model.tex_data[:model.tex_adr[1]].reshape(-1, 3)[:] = [29, 44, 58]
    for name, color in {
        "floor_mat": (.108, .155, .201),
        "table_mat": (.66, .723, .758),
        "block_mat": (1, .34, .04),
        "robot0:gripper_finger_mat": (.04, .17, .205),
        "robot0:gripper_mat": (.065, .34, .39),
    }.items():
        model.mat(name).rgba[:3] = color
    model.site("target0").rgba[3] = 0
    model.site("object0").rgba[3] = 0
    model.mat_emission[model.mat("block_mat").id] = .45
    # Hide the simulator's translucent mocap cross, not the articulated gripper.
    for i in range(model.ngeom):
        if model.body_mocapid[model.geom_bodyid[i]] >= 0:
            model.geom_rgba[i, 3] = 0


def line(scene, a, b, radius, color):
    geom = scene.geoms[scene.ngeom]
    kind = mujoco.mjtGeom.mjGEOM_CAPSULE
    mujoco.mjv_initGeom(geom, kind, np.zeros(3), np.zeros(3), np.eye(3).ravel(),
                        np.asarray(color, np.float32))
    mujoco.mjv_connector(geom, kind, radius, np.asarray(a), np.asarray(b))
    geom.specular = 0
    geom.category = int(mujoco.mjtCatBit.mjCAT_DECOR)
    geom.emission = .22
    scene.ngeom += 1


def guides(scene, goal, air):
    # All markers are visualization-only, so the robot cannot hit a grid or target.
    gray = (.43, .51, .56, .45)
    z = .40025
    for x in np.linspace(1.10, 1.50, 9):
        line(scene, [x, .4, z], [x, 1.10, z], .00054, gray)
    for y in np.linspace(.45, 1.05, 13):
        line(scene, [1.05, y, z], [1.55, y, z], .00054, gray)
    x, y, h = goal
    green = (.01, .51, .37, 1.)
    for height in ([z + .001, h] if air else [z + .001]):
        radius = .047
        angles = np.linspace(0, 2 * np.pi, 49)
        points = np.c_[x + radius * np.cos(angles), y + radius * np.sin(angles),
                       np.full(len(angles), height)]
        for i, (a, b) in enumerate(zip(points, points[1:])):
            if air and height < h and i % 3 == 0:
                continue
            line(scene, a, b, .001 if air and height < h else .0021, green)
    if air:
        for a in np.arange(z + .004, h - .007, .016):
            line(scene, [x, y, a], [x, y, a + .007], .001, green)
    else:
        for dx, dy in ((.012, 0), (0, .012)):
            line(scene, [x - dx, y - dy, z + .001], [x + dx, y + dy, z + .001], .0014, green)


class Scene:
    def __init__(self, result, trace):
        self.result, self.trace = result, trace
        self.env = gym.make(ENV_ID, render_mode=None, max_episode_steps=result["max_steps"])
        self.raw = self.env.unwrapped
        self.m = self.raw.model
        reset_fetch(self.env, result["seed"], result.get("goal_xy_m"))
        studio(self.m)
        self.air = result["task"] == "hold"
        self.closeup = camera(147, -24, .67, [1.316, .745, .552 if self.air else .515])
        self.wide = camera(121, -19, 1.81, [.96, .75, .49])

    def __enter__(self):
        self.renderer = mujoco.Renderer(self.m, HEIGHT, WIDTH)
        return self

    def __exit__(self, *args):
        self.renderer.close()
        self.env.close()

    def _view(self, cam):
        self.renderer.update_scene(self.raw.data, camera=cam)
        guides(self.renderer.scene, self.result["goal"], self.air)
        return self.renderer.render()

    def shoot(self):
        return self._view(self.closeup), self._view(self.wide)

    def play(self):
        # Fetch-v4 uses a free gripper (no post-step clamp). Its _mujoco_step
        # performs 20 mj_step ticks. Split only these ticks to capture slow motion.
        ticks, extra = divmod(self.raw.n_substeps, SAMPLES)
        if extra:
            raise ValueError("Frame spacing must divide the step interval")
        for row in self.trace:
            if row["step"]:
                self.raw._set_action(np.asarray(row["action"], np.float32))
                for k in range(SAMPLES):
                    mujoco.mj_step(self.m, self.raw.data, nstep=ticks)
                    if k == SAMPLES - 1:
                        self.raw._step_callback()
                    yield row, k + 1
            else:
                yield row, 0
            current = self.raw._get_obs()
            np.testing.assert_allclose(current["observation"], row["observation"],
                                       atol=1e-8, rtol=0)
            np.testing.assert_allclose(current["desired_goal"], row["goal"], atol=1e-8, rtol=0)
