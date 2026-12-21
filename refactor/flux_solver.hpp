/*
 * GridLock Refactor Fixture: Header (refactor/flux_solver.hpp)
 * Exercises: Type Hierarchy (Shift+Alt+H on FluxModel), Call Hierarchy (Ctrl+Alt+H
 * on compute_flux_step / evaluate_face), Go-to-Definition, and multi-file Rename.
 */
#pragma once

#include <cstddef>
#include <string>
#include <vector>

namespace gridlock_refactor {

class FluxModel {
public:
    virtual ~FluxModel() = default;
    virtual std::string label() const = 0;
    virtual double evaluate_face(double left_val, double right_val, double dt) const = 0;
};

class LaxFriedrichsModel : public FluxModel {
public:
    std::string label() const override;
    double evaluate_face(double left_val, double right_val, double dt) const override;
};

class UpwindModel : public FluxModel {
public:
    std::string label() const override;
    double evaluate_face(double left_val, double right_val, double dt) const override;
};

double compute_flux_step(const FluxModel &model, std::vector<double> &cells, double dt);

} // namespace gridlock_refactor
