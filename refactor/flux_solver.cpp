/*
 * GridLock Refactor Fixture: Implementation (refactor/flux_solver.cpp)
 * Exercises: Rename symbol (compute_flux_step), Extract Function (marked loop block),
 * Inlay Hints, and Call Hierarchy across header, implementation, and main.cpp.
 */
#include "flux_solver.hpp"

namespace gridlock_refactor {

std::string LaxFriedrichsModel::label() const {
    return "LaxFriedrichs";
}

double LaxFriedrichsModel::evaluate_face(double left_val, double right_val, double dt) const {
    return 0.5 * (left_val + right_val) - 0.5 * dt * (right_val - left_val);
}

std::string UpwindModel::label() const {
    return "Upwind";
}

double UpwindModel::evaluate_face(double left_val, double right_val, double dt) const {
    return left_val - dt * (left_val - right_val) * 0.25;
}

double compute_flux_step(const FluxModel &model, std::vector<double> &cells, double dt) {
    if (cells.size() < 2) {
        return 0.0;
    }

    std::vector<double> updated = cells;
    double total_flux = 0.0;

    /* Extract-Function candidate block */
    for (std::size_t i = 1; i + 1 < cells.size(); ++i) {
        double f_left = model.evaluate_face(cells[i - 1], cells[i], dt);
        double f_right = model.evaluate_face(cells[i], cells[i + 1], dt);
        double delta = f_right - f_left;
        updated[i] = cells[i] - dt * delta;
        total_flux += delta;
    }

    cells = updated;
    return total_flux;
}

} // namespace gridlock_refactor
